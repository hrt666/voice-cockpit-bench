// Project the host's interaction records into replay. All rule evaluation lives in Python.
export function isInteraction(report) {
  const scenario = report?.config?.scenario;
  return report?.schema === 'cabin.experiment-run.v1' && !!(scenario?.script?.interaction ||
    /^task-0[1-8]$/i.test(scenario?.id || ''));
}

const labels = {
  'interaction.started': '交互模拟开始', 'interaction.finished': '交互模拟结束',
  'task.pending': '任务等待中', 'task.result_ready': '服务计算完成 · 等待交付', 'task.result_received': '异步结果已到达',
  'task.accepted': '当前代际结果已接受', 'candidates.published': '候选列表已更新',
  'task.completed': '任务已完成', 'task.cancelled': '任务已取消', 'task.stale': '失效结果已拒绝',
  'task.status': '查询任务进度', 'speech.started': '开始播报', 'speech.segment': '分段已呈现',
  'speech.interrupted': '播报已打断', 'speech.resumed': '从游标恢复播报', 'speech.finished': '播报结束',
  'reference.resolved': '已绑定指代', 'reference.unresolved': '指代未解析',
  'assistant.decision': '模型选择工具', 'assistant.invalid_call': '工具调用格式无效',
  'assistant.ignored': '助手未启动动作', 'assistant.tool_error': '模拟工具未接受操作',
};
const audiences = {assistant: '向助手说', passenger: '对副驾说', backchannel: '附和'};
const cursorText = c => c && typeof c === 'object' ?
  '已消费 ' + c.consumed_samples + ' 样本，分段索引 ' + c.segment_index + '，段内偏移 ' + c.sample_offset : '';

export function interactionRows(events) {
  const decorated = new Map(), lastHeard = new Map();
  for (const e of events) {
    if (!Number.isFinite(e.virtual_ms)) continue;
    const d = e, parts = [], row = {virtual: d.virtual_ms};
    if (labels[e.kind]) row.label = labels[e.kind];
    if (d.scope) parts.push('范围 ' + d.scope);
    if (d.task_id) parts.push('任务 ' + d.task_id);
    if (d.revision != null) parts.push('第 ' + d.revision + ' 代');
    if (d.request_id) parts.push('请求 ' + d.request_id);
    if (d.playback_id) parts.push('播报 ' + d.playback_id);
    if (d.step_id) parts.push('输入步骤 ' + d.step_id);
    if (d.cause_order != null) parts.push('源事件 ' + d.cause_order);
    if (d.operation) row.text = d.operation;
    if (e.kind === 'user.utterance') {
      row.label = '乘员 · ' + (audiences[d.addressee] || '指向未采集');
      row.text = d.text;
      if (d.trigger_order) parts.push('由事件 ' + d.trigger_order + ' 触发');
      if (d.playback?.last_heard_candidate) parts.push('插入时已播到 ' + d.playback.last_heard_candidate);
    }
    if (e.kind === 'assistant.decision' && Array.isArray(d.decision?.calls)) {
      row.text = d.decision.calls.map(call => call.name).join('、');
      if (d.decision.model) parts.push(d.decision.model);
    }
    if (e.kind === 'speech.started') lastHeard.delete(d.playback_id);
    if (e.kind === 'speech.segment') {
      row.text = [d.ordinal != null && '第 ' + d.ordinal + ' 段', d.item_id, d.text].filter(Boolean).join(' · ');
      if (d.item_id) lastHeard.set(d.playback_id, d.item_id);
    }
    if (e.kind.startsWith('speech.')) {
      if (d.cursor) parts.push(cursorText(d.cursor));
      if (d.remaining_samples != null) parts.push('剩余 ' + d.remaining_samples + ' 样本');
      if (e.kind === 'speech.interrupted' || e.kind === 'speech.resumed') {
        const heard = lastHeard.get(d.playback_id);
        parts.push(heard ? '已呈现到 ' + heard : '此前尚无已呈现候选');
      }
      if (d.observation === 'sink_acknowledged_pcm') parts.push('模拟播放端已确认');
    }
    if (e.kind === 'reference.resolved') {
      row.text = [d.reference_kind, d.item_id].filter(Boolean).join(' · ');
      parts.push(d.segment_order ? '所指分段事件 ' + d.segment_order : '对应已播分段未采集');
    }
    if (e.kind === 'candidates.published' && Array.isArray(d.candidate_ids)) row.text = d.candidate_ids.join('、');
    if (e.kind === 'task.stale') {
      row.text = [d.operation, {superseded: '已换代', cancelled: '已取消'}[d.reason] || d.reason].filter(Boolean).join(' · ');
      if (d.current_revision != null) parts.push('当前第 ' + d.current_revision + ' 代');
      if (Array.isArray(d.visible_candidate_ids)) parts.push('当前可见候选 ' + (d.visible_candidate_ids.join('、') || '无'));
    }
    if (e.kind === 'task.status' && Array.isArray(d.tasks)) {
      row.text = d.tasks.map(t => [t.scope, t.task_id, '第 ' + t.revision + ' 代', {pending:'等待中', completed:'已完成', cancelled:'已取消'}[t.status] || t.status].join(' · ')).join(' / ');
    }
    if (e.kind === 'interaction.finished') {
      row.text = d.ledger_complete ? '已归档完整提交账本' : '提交账本完整性未采集';
      if (d.unmet_steps?.length) parts.push('未触发 ' + d.unmet_steps.join('、'));
    }
    row.note = parts.filter(Boolean).join(' · ');
    decorated.set(e.order, row);
  }
  return decorated;
}

export function applyEvaluation(side, report, evaluation) {
  if (!isInteraction(report)) return side;
  const keys = {passed:'通过', failed:'失败', insufficient:'证据不足'};
  side.verdict = Object.hasOwn(keys, evaluation?.status) ? evaluation.status : 'insufficient';
  side.scoreSource = 'evaluate_interaction · 宿主时间线与模拟引擎账本';
  side.interaction = true;
  side.reasons = [];
  for (const check of evaluation?.checks || []) {
    const orders = (check.orders || []).filter(Number.isInteger);
    side.reasons.push({id: check.id, status: check.status, text: [keys[check.status] || '证据不足', check.label, check.reason].join(' · '), orders});
  }
  if (!side.reasons.length) side.reasons.push({text:'证据不足 · 归档缺少可核对的交互时间线或判据。'});
  return side;
}
