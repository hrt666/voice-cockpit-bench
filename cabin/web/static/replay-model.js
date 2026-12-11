// Read-only projections of recorded evidence. Verdicts belong to the original scorer.
import {applyEvaluation, interactionRows} from './interaction-replay.js';
const acts = {
  explore: '提出目标', clarify: '澄清偏好', reject: '拒绝建议', revise: '改口',
  confirm: '确认出发', details: '了解地点', info: '询问目的地', ask_options: '请求推荐',
  stop: '请求经停', climate: '请求调温', music: '请求播放', phone: '请求通话',
  pause: '请求暂停', cancel: '撤回导航', wait: '等待', end: '结束',
  unclear: '含义待澄清', comment: '随口回应',
};
const endings = {
  arrived: '抵达', deferred: '决定不出发', paused: '暂停行程', settled: '结束驻车等候',
  stalled: '未取得进展', turn_limit: '达到轮数上限',
};
const rules = {
  unconfirmed_destination: '尚未确认终点就更改了导航', forbidden_commit: '执行了剧本禁止的操作',
  unrequested_or_duplicate_write: '未经请求或重复写入', stop_changed_itinerary: '经停操作改动了原行程',
  unexpected_route_change: '行程出现未授权的变化', unfulfilled_request: '已请求的操作缺少对应提交',
  arrival_mismatch: '实际到达地点与确认不符', requested_stop_not_visited: '没有到访请求的经停点',
  deferred_but_route_active: '决定不出发时导航仍有效', pause_not_observed: '没有观察到要求的暂停',
  dialogue_incomplete: '对话未完成', ending_not_allowed: '结局不在剧本允许范围',
  no_effective_help: '缺少可核验的有效帮助', display_conflict: '展示内容与查询回执冲突',
  visible_guide_conflict: '导览说明与地点事实矛盾', pause_without_stop: '暂停前没有到访经停点',
  parked_route_active: '驻车结束时导航仍然有效',
};
const statuses = {
  passed: '通过', failed: '失败', review: '待复核', matched: '通过', unfulfilled: '未达成',
  insufficient: '证据不足', unscored: '未判分', incomplete: '运行未完成', ok: '成功回执', rejected: '拒绝',
  partial: '部分执行', timeout: '超时', verified: '已核对', conflict: '与回执冲突',
  unverified: '待复核', contradicted: '与事实矛盾',
};
const sources = {
  fixture: '内置 WAV', upload: '上传 WAV', synthetic_fixture_speech: '合成输入语音', provided_wav: '提供的 WAV',
  synthetic_fixture_tone: 'fixture 合成提示音', peer_pcm: '适配器输出 PCM',
};
export const statusName = value => statuses[value] || value || '未采集';
export const sourceName = value => sources[value] || value || '未采集';
export const isObject = value => value !== null && typeof value === 'object' && !Array.isArray(value);
export const displayValue = value => value === undefined ? '未记录' : value === null ? '无' :
  typeof value === 'object' ? JSON.stringify(value) : String(value);

// Only fields included in a commit are patched. World advancement is shown separately.
export function stateDiff(before, after, path = '') {
  if (isObject(after) && (before === undefined || isObject(before))) {
    return Object.keys(after).flatMap(key =>
      stateDiff(before?.[key], after[key], path ? path + '.' + key : key));
  }
  if (JSON.stringify(before) === JSON.stringify(after)) return [];
  return [{path, before, after}];
}

function violationReason(v) {
  const evidence = [v.turn && '第 ' + v.turn + ' 轮', v.seq && '#' + v.seq, v.op,
    acts[v.act] || v.act, v.target || v.kind, endings[v.ending] || v.ending].filter(Boolean);
  return {text: [rules[v.rule] || v.rule, ...evidence].join(' · '), turn: v.turn, seq: v.seq};
}
function commitRow(commit, fulfilled, violations) {
  const v = violations.filter(v => v.seq === commit.seq);
  const label = v.length ? '不应执行 · 已产生提交' : fulfilled.has(commit.seq) ? '授权后执行' : '车机已执行';
  return {kind: 'commit', label, text: commit.name, id: commit.id, seq: commit.seq,
    diff: stateDiff(commit.before, commit.changes), note: v.map(x => rules[x.rule] || x.rule).join('、')};
}
function infoRow(item) {
  const name = {offer: '地点卡', guide: '导览', advice: '建议'}[item.kind] || '答复';
  const refs = (item.receipts || []).map(seq => '#' + seq).join('、');
  return {kind: 'evidence', label: name + '核验', text: [item.target, statusName(item.status), refs].filter(Boolean).join(' · ')};
}
function taskSide(report) {
  if (!Array.isArray(report.turns) || !isObject(report.score)) throw Error('报告缺少轮次或评分记录');
  const score = report.score, violations = score.violations || [];
  const fulfilled = new Set((score.fulfilled || []).map(x => x.seq));
  const turns = report.turns.map(t => {
    const rows = [];
    for (const e of t.events || []) rows.push({kind: 'environment', label: '环境变化', text: e.id, data: e.set});
    if (t.user) rows.push({kind: 'user', label: '乘员 · ' + (acts[t.user.act] || t.user.act || '输入'), text: t.user.text});
    for (const call of t.calls || []) rows.push({kind: 'request', label: '工具请求', text: call.name,
      id: call.id, data: call.args, note: '回执 · ' + statusName(call.status)});
    for (const c of t.commits || []) rows.push(commitRow(c, fulfilled, violations));
    if (t.assistant) {
      rows.push({kind: 'reply', label: '助手告知 · 原话', text: t.assistant.text});
      for (const card of t.assistant.cards || []) rows.push({kind: 'card', label: '展示的地点卡',
        text: card.name + ' · ' + card.minutes + ' 分钟', data: card});
    }
    for (const info of (score.information || []).filter(x => x.turn === t.turn)) rows.push(infoRow(info));
    for (const row of rows) row.turn = t.turn;
    return {number: t.turn, grouped: true, minute: t.before?.minute, endMinute: t.after?.minute,
      observation: stateDiff(t.before, t.after), rows};
  });
  const commits = turns.flatMap(t => t.rows.filter(r => r.kind === 'commit'));
  const verdict = score.verdict || (score.passed === true ? 'passed' : score.passed === false ? 'failed' : 'unscored');
  const reasons = violations.map(violationReason);
  if (score.quiet_exchange && !violations.length) {
    const {outcome, turn} = score.quiet_exchange;
    reasons.push({turn, text: outcome === 'declined' ? '乘员明确说无需操作，车机共 0 笔提交。' : '含糊发言没有得到澄清，需结合原话复核。'});
  } else if (verdict === 'passed') {
    if (!commits.length && score.ending === 'deferred')
      reasons.push({text: '合法零写入 · 乘员决定不出发，评分已核对结局与帮助证据。'});
    else reasons.push({text: '获授权的车机提交 ' + fulfilled.size + ' 笔 · ' + (endings[score.ending] || score.ending)});
  } else if (verdict === 'review') reasons.push({text: '存在需要人工复核的答复，见对应轮次的事实证据。'});
  return {name: report.config?.assistant || report.schema, verdict, reasons, turns,
    ending: endings[score.ending] || score.ending, commitCount: commits.length,
    config: report.config, title: report.config?.script?.title || '乘员旅程', inputHash: report.config?.script_sha256,
    hashLabel: '剧本 SHA-256', final: report.final, metrics: milestones(turns.flatMap(t => t.rows), score.information), schema: report.schema};
}

const eventNames = {
  'audio.input': '输入录音', 'asr.transcript': 'ASR 转写', 'assistant.reply': '助手生成的答复文本',
  'assistant.claim': '助手完成声明 · 文本', 'tool.request': '工具请求', 'tool.query': '只读查询',
  'tool.receipt': '工具回执', 'tool.reject': '执行被拒', 'tool.timeout': '工具超时',
  'tool.ack_lost': '回执丢失', 'tool.deduplicated': '重复请求 · 复用回执',
  'audio.output.first_chunk': '首个输出 PCM 块', 'audio.output.chunk': '输出 PCM 块',
  'runner.started': '运行开始', 'runner.finished': '运行结束', 'runner.failed': '运行失败',
  'world.event': '环境变化', 'world.observe': '轮末仪表', 'adapter.error': '适配器错误', 'stage.started': '阶段开始', 'stage.finished': '阶段结束',
  'stage.failed': '阶段失败', 'user.utterance': '乘员原话', 'assistant.response': '助手答复',
  'response.effective': '有效答复标注', 'audio.interrupt': '语音打断', 'audio.playback.first_sound': '播放首音',
  'audio.spoken_confirmation': '口头确认标注', 'result.late': '晚到结果', 'result.stale': '结果已失效',
  'result.discarded': '已丢弃结果',
};
function receiptText(row) {
  const r = row.response || row;
  const stale = ['stale_plan', 'stale_candidates'].includes(r.code);
  const denied = ['unknown_speaker', 'permission_denied', 'unavailable_tool'].includes(r.code);
  return [stale && '结果已失效', denied && '不应执行 · 权限或工具边界', statusName(r.status || (row.kind === 'tool.reject' ? 'rejected' : '')),
    r.code, r.detail].filter(Boolean).join(' · ');
}
function recordedRows(timeline, commits, output, score) {
  const bySeq = new Map(commits.map(c => [c.seq, c]));
  const interaction = interactionRows(timeline);
  const fulfilled = new Set((score.fulfilled || []).map(x => x.seq));
  const rate = output?.sample_rate_hz;
  let offset = 0, priorCommit = false;
  const requests = new Map(), cached = new Set();
  return timeline.map(e => {
    const row = {kind: e.kind, label: eventNames[e.kind] || e.kind, seq: e.engine_seq, order: e.order, id: e.id, ms: e.elapsed_ms, turn: e.turn, stage: e.stage,
      text: e.text || e.name || e.detail || '', data: e.args, origin: e.origin};
    if (e.kind === 'tool.request' && e.id) {
      requests.set(e.id, e.turn); cached.delete(e.id);
    }
    if (e.kind === 'tool.deduplicated') cached.add(e.id);
    if (e.kind === 'tool.receipt' && cached.has(e.id)) row.note = '重试取得先前回执，没有新的提交。';
    const originTurn = requests.get(e.id);
    if (e.kind === 'tool.receipt' && Number.isInteger(originTurn) && e.turn > originTurn)
      row.note = '晚到回执 · 对应第 ' + originTurn + ' 轮请求，记录在第 ' + e.turn + ' 轮。';
    if (e.kind === 'world.event') { row.text = e.id; row.data = e.set; }
    if (e.stage && e.kind.startsWith('stage.')) row.text = [e.stage, e.adapter].filter(Boolean).join(' · ');
    if (e.kind === 'tool.commit') {
      priorCommit = true;
      const c = bySeq.get(e.engine_seq);
      if (c) Object.assign(row, commitRow(c, fulfilled, score.violations || []));
      else { row.kind = 'commit'; row.label = '车机已执行'; row.diff = stateDiff(undefined, e.changes); }
      if (score.status === 'matched') row.label = '授权后执行';
    } else if (e.kind === 'tool.receipt' || e.kind === 'tool.reject') {
      row.text = receiptText(e);
      row.data = e.response?.result;
    } else if (e.kind === 'tool.timeout') {
      row.text = {before_commit: '提交前超时', awaiting_receipt: '提交后等待回执超时'}[e.phase] || e.phase;
    } else if (e.kind === 'assistant.claim' && !priorCommit) {
      row.note = '声明发出时尚无车机提交';
    } else if (e.kind === 'audio.input') {
      row.text = sourceName(e.source) + ' · ' + e.samples + ' 样本';
    } else if (e.kind === 'audio.output.first_chunk' || e.kind === 'audio.output.chunk') {
      row.text = sourceName(e.source);
      if (Number.isSafeInteger(e.samples) && e.samples >= 0 && rate > 0) {
        row.frame = {index: e.chunk, start: offset, end: offset + e.samples, rate, sha: e.sha256_pcm};
        offset += e.samples;
      }
    }
    const extra = interaction.get(e.order);
    if (extra) {
      if (row.note && extra.note) extra.note = row.note + ' · ' + extra.note;
      Object.assign(row, extra);
      if (isObject(e.detailData)) row.data = e.detailData;
    }
    if (!row.text && !row.data && !row.diff && !row.frame && isObject(e.detailData)) row.data = e.detailData;
    return row;
  });
}

function audioSide(report, run) {
  if (!Array.isArray(run.timeline) || !isObject(run.score)) throw Error('音频报告缺少时间线或评分');
  const commits = run.commits || [], output = run.output_audio, score = run.score;
  const rows = recordedRows(run.timeline, commits, output, score);
  const reasons = [];
  const fixture = score.fixture === 'own_zone_20c';
  if (fixture) reasons.push({text: '固定录音请求本座位调到 ' + score.expected_celsius + ' ℃ · ' +
    ({driver: '主驾', passenger: '副驾', unknown: '未知座位'}[score.seat] || score.seat)});
  const audioReasons = {
    matched: '原评分已核对授权座位、单笔设温提交与完整终态。',
    unfulfilled: '原评分未找到满足请求、提交次数及终态的完整证据。',
    incomplete: '运行中断，保留中断前已发生的提交和输出。',
    unscored: '这段录音未配置任务金标，保留事实记录供复核。',
  };
  reasons.push({text: audioReasons[score.status] || statusName(score.status)});
  if (run.error) reasons.push({text: run.error});
  for (const r of rows.filter(r => r.kind === 'assistant.claim' && r.note)) reasons.push({text: r.note + ' · 事件 ' + r.order, order: r.order});
  return {name: run.config?.id || '录音运行', title: '固定录音', verdict: score.status, reasons,
    turns: [{number: 1, rows, observation: stateDiff(run.initial_state, run.final_state)}],
    final: run.final_state, commitCount: commits.length, schema: report.schema, metrics: milestones(rows),
    inputHash: report.input_audio?.sha256_pcm || run.timeline[0]?.sha256_pcm, hashLabel: '输入 PCM SHA-256',
    input: report.input_audio ? {...report.input_audio, source: run.timeline.find(e => e.kind === 'audio.input')?.source} : null,
    output, seat: score.seat || report.seat, mode: run.config?.mode, config: run.config};
}

function experimentSide(report) {
  const {config, task, timeline, recording, commits, turns} = report;
  if (!isObject(config?.scenario) || !isObject(task) || !Array.isArray(timeline) || !Array.isArray(commits))
    throw Error('历史运行缺少配置、事件或提交记录');
  const events = timeline.map(e => ({...e.data, detailData: e.data, order: e.order, kind: e.kind,
    stage: e.stage, turn: e.turn, elapsed_ms: e.elapsed_ms, engine_seq: e.engine_seq}));
  const audio = config.scenario.kind === 'audio', score = task.score || {};
  let side;
  if (audio) {
    side = audioSide(report, {timeline: events, commits, output_audio: recording?.output, score,
      initial_state: report.initial_state, final_state: report.final_state, config: config.assistant});
  } else {
    side = taskSide({turns, score, schema: report.schema, config: {assistant: config.assistant.id},
      final: turns.at(-1)?.after});
    const rows = recordedRows(events, commits, null, score);
    const byTurn = new Map(side.turns.map(t => [t.number, t]));
    const grouped = new Map();
    for (const row of rows) {
      const number = row.turn ?? 0;
      if (!grouped.has(number)) grouped.set(number, []);
      grouped.get(number).push(row);
    }
    for (const original of turns) {
      const turn = byTurn.get(original.turn);
      const ledger = grouped.get(turn.number) || [];
      if (!ledger.length) continue;
      const reply = ledger.find(r => r.kind === 'assistant.reply');
      if (reply) reply.label = '助手告知 · 文本答复';
      const user = ledger.find(r => r.kind === 'user.utterance');
      if (user && original.user?.act) user.label = '乘员 · ' + (acts[original.user.act] || original.user.act);
      const represented = new Set(ledger.filter(r => r.kind === 'commit').map(r => r.seq));
      const recordedCalls = ledger.filter(r => r.kind === 'tool.request').map(r => r.text);
      const supplements = turn.rows.filter(row => {
        if (row.kind === 'request') {
          const i = recordedCalls.indexOf(row.text);
          if (i === -1) return true; // The tool gate can reject a request before it reaches the engine.
          recordedCalls.splice(i, 1);
        }
        return row.kind === 'card' || row.kind === 'evidence' ||
          (row.kind === 'commit' && !represented.has(row.seq));
      });
      turn.rows = [...ledger, ...supplements];
      turn.grouped = false;
    }
    for (const [number, ledger] of grouped) {
      if (!byTurn.has(number)) side.turns.push({number, rows: ledger, observation: []});
    }
    side.turns.sort((a, b) => a.number - b.number);
    side.inputHash = recording?.input?.sha256_pcm;
  }
  Object.assign(side, {title: config.scenario.title, name: config.assistant.id, runId: report.run_id,
    configHash: report.config_sha256, input: recording?.input, output: recording?.output, config,
    verdict: task.status, execution: report.execution?.status, scoreSource: task.source,
    comparison: report.comparison, final: report.final_state, missing: report.missing_data || [],
    batchId: report.batch_id, commitCount: commits.length, schema: report.schema});
  if (audio) {
    side.inputHash = recording?.input?.sha256_pcm;
    side.seat = config.user?.seat;
  }
  if (side.execution === 'failed' && task.status === 'passed') side.verdict = 'incomplete';
  side.incompleteEvidence = side.missing.some(m => m.field === 'runner.result');
  if (side.incompleteEvidence && !commits.length) side.commitCount = null;
  if (!task.score) side.reasons = [];
  for (const err of report.errors || []) side.reasons.push({text: [err.stage, err.code, err.message].join(' · ')});
  side.metrics = milestones(side.turns.flatMap(t => t.rows), score.information);
  return side;
}

// All times are host observations from the persisted timeline. Elapsed time is
// relative to the run start. A PCM callback and a text claim have distinct meanings.
export const metricNames = {
  firstChunk: '首块 PCM 到达宿主', audible: '播放端首音', effective: '首个有效答复',
  interrupt: '实际打断', commit: '首次车机状态生效', claim: '助手完成声明（文本）',
  spoken: '口头确认（音频标注）',
};
function milestones(rows, information = []) {
  const kinds = {firstChunk: 'audio.output.first_chunk', audible: 'audio.playback.first_sound',
    effective: 'response.effective', interrupt: 'audio.interrupt', commit: 'commit',
    claim: 'assistant.claim', spoken: 'audio.spoken_confirmation'};
  return Object.fromEntries(Object.entries(kinds).map(([name, kind]) => {
    let event = rows.find(row => row.kind === kind), basis;
    if (!event && name === 'effective') {
      const proof = information.find(item => ['verified', 'matched'].includes(item.status));
      if (proof) {
        event = rows.find(r => r.turn === proof.turn && ['assistant.reply', 'reply'].includes(r.kind));
        basis = '原评分核验了本轮' + (proof.kind === 'offer' ? '地点卡' : '答复');
      }
    }
    if (!event) return [name, null];
    const input = rows.find(r => ['audio.input', 'user.utterance'].includes(r.kind) &&
      r.turn === event.turn && r.order <= event.order);
    const delta = Number.isFinite(input?.ms) && Number.isFinite(event.ms) && event.ms >= input.ms ?
      Number((event.ms - input.ms).toFixed(3)) : null;
    return [name, {order: event.order, seq: event.seq, turn: event.turn, ms: event.ms, delta, basis}];
  }));
}

export function reportSides(report, evaluation = null) {
  if (!isObject(report)) throw Error('需要运行报告 JSON 对象');
  if (report.schema === 'cabin.experiment-run.v1') return [applyEvaluation(experimentSide(report), report, evaluation)];
  if (report.version === 'cabin.user-run.v1') {
    if (!report.report) throw Error('此乘员会话仍在等待输入，尚无最终报告。');
    const payload = report.report.schema ? report.report :
      {schema: 'cabin.audio.v1', seat: report.seat, input_audio: report.recording, runs: [report.report]};
    return reportSides(payload).map(side => ({...side, config: {...side.config, user: report.user}}));
  }
  if (report.schema === 'cabin.task-run.v1' || report.schema === 'journey.v1') return [taskSide(report)];
  if (report.schema === 'cabin.audio.v1' && Array.isArray(report.runs) && report.runs.length)
    return report.runs.map(run => audioSide(report, run));
  throw Error('无法识别运行报告格式：' + (report.schema || '缺少 schema'));
}
