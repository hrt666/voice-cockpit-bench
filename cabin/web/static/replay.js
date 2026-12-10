import {displayValue, metricNames, reportSides, sourceName, statusName} from './replay-model.js';
import {isInteraction} from './interaction-replay.js';

const byId = id => document.getElementById(id);
const make = (tag, text, className) => {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (className) el.className = className;
  return el;
};
const entries = new Map(), localAudio = [];
let sides = [], turn = 1, point = null, revision = 0, imported = 0;
const clocks = {minute: '模拟分钟', virtual: '交互虚拟时间（ms）', ms: '宿主经过时间（ms）', frame: '输出音轨位置（ms）', order: '事件序号'};
const runId = /^[a-f0-9]{32}$/;

function message(text, error = false) {
  byId('replay-status').textContent = text;
  byId('replay-status').classList.toggle('error', error);
}
async function get(path) {
  const response = await fetch(path);
  const result = await response.json();
  if (!response.ok) throw Error(result.error || '读取失败 · HTTP ' + response.status);
  return result;
}
function entryTitle(e) {
  if (e.label) return e.label;
  return e.scenario ? [e.scenario, e.assistant, e.created_at?.slice(0, 19).replace('T', ' '), e.run_id.slice(0, 8)]
    .filter(Boolean).join(' · ') : e.run_id;
}
function fillPicker(id, selected, except) {
  const select = byId(id);
  select.replaceChildren(new Option(id === 'run-a' ? '选择历史运行' : '单侧查看', ''));
  for (const [key, entry] of entries) if (key !== except) select.add(new Option(entryTitle(entry), key));
  select.value = selected || '';
}
function setPicks(a, b) {
  fillPicker('run-a', a);
  fillPicker('run-b', b === a ? '' : b, a);
  byId('run-b').disabled = !a;
}
async function openReport(report, archiveId) {
  if (!isInteraction(report)) return reportSides(report);
  let result;
  if (archiveId) {
    result = await get('/api/replay/runs/' + archiveId + '/interaction');
  } else {
    const response = await fetch('/api/replay/interaction', {method: 'POST',
      headers: {'Content-Type':'application/json'}, body: JSON.stringify(report)});
    result = await response.json();
    if (!response.ok) throw Error(result.error || '无法核对交互报告。');
  }
  return reportSides(report, result.evaluation);
}
async function read(key) {
  const entry = entries.get(key);
  if (!entry.side) {
    entry.side = (await openReport(await get('/api/experiments/runs/' + key), key))[0];
    entry.side.archivedId = key;
  }
  return entry.side;
}
function peer(a) {
  const entry = entries.get(a);
  if (!entry?.comparison?.key) return '';
  const pair = [...entries].find(([k, e]) => k !== a && e.batch_id === entry.batch_id &&
    e.comparison?.key === entry.comparison.key && e.assistant !== entry.assistant);
  return pair?.[0] || '';
}
function comparison(a, b) {
  if (!b) return '已打开单次运行。';
  if (a.comparison?.key && a.comparison.key === b.comparison?.key) {
    if (a.comparison.kind === 'fixed_wav' && b.comparison.kind === 'fixed_wav' &&
        a.comparison.strict_audio && b.comparison.strict_audio && a.inputHash && a.inputHash === b.inputHash) {
      if (a.configHash && a.configHash === b.configHash) return '固定录音重复运行 · 相同输入、座位及助手配置。';
      return '固定录音 A/B · 输入 PCM、座位和场景相同。';
    }
    if (a.comparison.kind === 'human_input') return '相同真人输入 · 两侧分别展示各自的助手回复。';
    if (a.comparison.kind === 'dynamic_seed') return '同条件动态运行 · 两侧乘员可走不同分支。';
  }
  if (a.inputHash && a.inputHash === b.inputHash && a.output && b.output && a.seat && a.seat === b.seat)
    return '两侧使用相同输入 PCM 和座位。';
  return '并排查看 · 两侧分别使用各自保存的实验条件。';
}
async function show(a, b, updateUrl = true) {
  if (a === b) b = '';
  const version = ++revision;
  setPicks(a, b); byId('replay-content').hidden = true; clearAudio();
  if (updateUrl) {
    const params = new URLSearchParams();
    if (runId.test(a)) params.set('run', a);
    if (runId.test(b)) params.set('compare', b);
    history.replaceState(null, '', location.pathname + (params.size ? '#' + params : ''));
  }
  byId('id-a').value = runId.test(a) ? a : '';
  byId('id-b').value = runId.test(b) ? b : '';
  if (!a) { sides = []; message('选择历史运行或打开已导出的 JSON 报告。'); return; }
  message('正在读取运行记录…');
  try {
    const selection = await Promise.all([a, b].filter(Boolean).map(read));
    if (version !== revision) return;
    sides = selection; point = null;
    const numbers = [...new Set(sides.flatMap(s => s.turns.map(t => t.number)))].sort((x, y) => x - y);
    turn = numbers.find(n => n > 0) ?? numbers[0];
    byId('turn').replaceChildren(...numbers.map(n => new Option(turnName(n), n)));
    byId('turn').value = String(turn);
    byId('clock').replaceChildren(...Object.entries(clocks).filter(([key]) => sides.some(s => supports(s, key)))
      .map(([key, label]) => new Option(label, key)));
    byId('time').value = byId('clock').value === 'order' ? '1' : '0';
    byId('seek').disabled = !byId('clock').length;
    for (const id of ['outcomes', 'timeline', 'audio']) byId(id).classList.toggle('single', sides.length === 1);
    byId('outcomes').replaceChildren(...sides.map(outcome));
    byId('audio').replaceChildren(...sides.map(audioPanel));
    byId('replay-content').hidden = false;
    drawTimeline();
    message(comparison(...sides));
  } catch (e) { if (version === revision) message(e.message, true); }
}
const turnName = n => n === 0 ? '运行级事件' : '第 ' + n + ' 轮';
function sideName(side, i) { return (i === 0 ? 'A' : 'B') + ' 侧 · ' + side.name; }
function details(label, child) {
  const d = make('details', undefined, 'more');
  d.append(make('summary', label), child);
  return d;
}
const code = data => make('pre', JSON.stringify(data, null, 2), 'event-data');
function outcome(side, i) {
  const card = make('article', undefined, 'box'), head = make('div', undefined, 'head'), pad = make('div', undefined, 'pad');
  const result = statusName(side.verdict);
  const tone = ['passed', 'matched'].includes(side.verdict) ? 'passed' :
    ['failed', 'unfulfilled', 'incomplete'].includes(side.verdict) ? 'failed' : 'review';
  head.append(make('h3', sideName(side, i)), make('strong', result, 'result-status ' + tone));
  const count = side.commitCount == null ? '提交数未采集' : side.commitCount + ' 笔车机提交' + (side.incompleteEvidence ? '（已记录，总数未知）' : '');
  const execution = {completed: '运行完成', failed: '运行失败'}[side.execution];
  const rows = side.turns.flatMap(t => t.rows);
  const requests = rows.filter(r => r.kind === 'request' || r.kind === 'tool.request').length;
  const claims = rows.filter(r => r.kind === 'assistant.claim').length;
  const replies = rows.filter(r => r.kind === 'reply' || r.kind === 'assistant.reply').length;
  const observations = side.commitCount == null ? [count] : [requests + ' 次工具请求', count,
    claims ? claims + ' 条完成声明' : replies ? replies + ' 条答复文本' : '未记录答复文本'];
  pad.append(make('strong', side.title), make('p', [execution, side.ending, ...observations].filter(Boolean).join(' · ')));
  const why = make('ul', undefined, 'reasons'), verified = make('ul', undefined, 'reasons');
  for (const r of side.reasons) {
    const item = make('li', r.text);
    if (r.id) item.dataset.checkId = r.id;
    for (const order of r.orders || []) {
      const go = make('button', '事件 ' + order, 'jump-link');
      go.type = 'button';
      go.onclick = () => {
        pickTime('order', order);
        byId('timeline-title').scrollIntoView({block:'start'});
      };
      item.append(' ', go);
    }
    if (r.turn || r.order) {
      const go = make('button', '定位证据', 'jump-link');
      go.type = 'button'; go.onclick = () => {
        if (r.turn) pickTurn(r.turn, r.seq, i);
        else pickTime('order', r.order);
        byId('timeline-title').scrollIntoView({block: 'start'});
      };
      item.append(' ', go);
    }
    (r.status === 'passed' ? verified : why).append(item);
  }
  if (why.childElementCount) pad.append(why);
  if (verified.childElementCount) pad.append(details('已核对 ' + verified.childElementCount + ' 项', verified));
  if (side.inputHash) pad.append(make('p', side.hashLabel + ' · ' + side.inputHash, 'digest'));
  if (side.runId) pad.append(make('p', '运行 ' + side.runId, 'digest'));
  if (side.archivedId) {
    const back = make('a', '返回实验详情', 'back-to-run');
    back.href = '/experiments#run=' + side.archivedId;
    pad.append(back);
  }
  const metadata = {报告格式: side.schema, 评分来源: side.scoreSource, 配置摘要: side.configHash,
    实验条件: side.config, 最终车况: side.final};
  pad.append(details('运行条件与最终车况', code(metadata)));
  if (side.missing?.length) {
    const list = make('ul', undefined, 'reasons');
    for (const gap of side.missing) list.append(make('li', gap.field + ' · ' + gap.reason));
    pad.append(details('产物中的缺失项', list));
  }
  card.append(head, pad); return card;
}
function diffTable(diff) {
  if (!diff?.length) return make('p', '没有记录到字段变化。', 'subtle');
  const table = make('table', undefined, 'changes'), header = table.createTHead().insertRow();
  for (const name of ['状态字段', '之前', '之后']) header.append(make('th', name));
  const body = table.createTBody();
  for (const d of diff) {
    const tr = body.insertRow();
    for (const val of [d.path, displayValue(d.before), displayValue(d.after)]) tr.append(make('td', val, 'value'));
  }
  return table;
}
function eventItem(row, active) {
  const li = make('li'), head = make('div', undefined, 'event-head');
  if (active) { li.classList.add('current'); li.setAttribute('aria-current', 'true'); }
  const ref = [row.order != null && '事件 ' + row.order, row.seq != null && '账本 #' + row.seq,
    Number.isFinite(row.ms) && row.ms + ' ms', row.origin === 'tool_gate' && '工具入口', row.id].filter(Boolean).join(' · ');
  head.append(make('strong', row.label, 'event-label' + (row.kind === 'commit' ? ' event-commit' : '')));
  const timeRef = [ref, Number.isFinite(row.virtual) && '虚拟 ' + row.virtual + ' ms'].filter(Boolean).join(' · ');
  if (timeRef) head.append(make('small', timeRef, 'replay-ref'));
  li.append(head);
  if (row.text) li.append(make('p', row.text, 'event-text'));
  if (row.note) li.append(make('p', row.note, 'event-note'));
  if (row.diff) li.append(diffTable(row.diff));
  if (row.frame) {
    const f = row.frame;
    li.append(make('p', '块 ' + f.index + ' · 样本 [' + f.start + ', ' + f.end + ') · 输出位置 ' +
      (f.start * 1000 / f.rate) + '–' + (f.end * 1000 / f.rate) + ' ms', 'event-note'));
    if (f.sha) li.append(make('small', 'PCM ' + f.sha, 'digest'));
  }
  if (row.data && Object.keys(row.data).length) li.append(details(row.kind === 'tool.receipt' ? '查看回执内容' : '查看记录字段', code(row.data)));
  return li;
}
function supports(side, key) {
  return side.turns.some(t => key === 'minute' ? Number.isFinite(t.minute) :
    t.rows.some(r => key === 'frame' ? !!r.frame : Number.isFinite(r[key])));
}
function locate(side, i) {
  if (!point || point.key === 'seq') {
    const t = side.turns.find(t => t.number === turn);
    return {t, row: point?.side === i ? t?.rows.find(r => r.seq === point.value) : null};
  }
  const {key, value} = point;
  if (!supports(side, key)) return {note: '该侧未采集此时间基准。'};
  if (key === 'minute') {
    const t = side.turns.filter(t => t.minute <= value).at(-1);
    if (t && (!Number.isFinite(t.endMinute) || value <= t.endMinute)) return {t};
  } else {
    let last;
    for (const t of side.turns) {
      for (const row of t.rows) {
        if (key === 'frame') {
          const f = row.frame;
          if (f && value >= f.start * 1000 / f.rate && value < f.end * 1000 / f.rate) return {t, row};
        } else if (Number.isFinite(row[key]) && row[key] <= value && (!last || row[key] >= last.row[key])) last = {t, row};
      }
    }
    if (last && side.turns.some(t => t.rows.some(r => Number.isFinite(r[key]) && r[key] >= value))) return last;
  }
  return {note: '该位置超出该侧的记录范围。'};
}
function drawTimeline() {
  const slots = sides.map(locate);
  const position = point && point.key !== 'seq' ? clocks[point.key] + ' · ' + point.value : (turn == null ? '暂无轮次' : turnName(turn));
  byId('position').textContent = position;
  const commonTurn = slots[0]?.t?.number;
  byId('turn').value = commonTurn != null && slots.every(s => !s.t || s.t.number === commonTurn) ? String(commonTurn) : '';
  byId('timeline').replaceChildren(...slots.map(({t, row, note}, i) => {
    const section = make('article', undefined, 'evidence-side');
    section.append(make('h3', sideName(sides[i], i) + (t ? ' · ' + turnName(t.number) : ''), 'side-title'));
    if (!t) { section.append(make('p', note || '该侧没有这一轮。', 'missing')); return section; }
    if (Number.isFinite(t.minute)) section.append(make('p', '模拟时间 ' + t.minute + ' 分钟', 'subtle'));
    if (t.grouped) section.append(make('p', '此报告按轮归集。轮内请求和提交的精确交错顺序未采集。', 'subtle'));
    const list = make('ol', undefined, 'event-list');
    list.tabIndex = 0; list.setAttribute('aria-label', sideName(sides[i], i) + ' 的事件');
    list.append(...t.rows.map(r => eventItem(r, r === row)));
    section.append(list);
    if (t.observation?.length) section.append(details('轮内仪表变化', diffTable(t.observation)));
    return section;
  }));
  for (const current of byId('timeline').querySelectorAll('[aria-current=true]')) {
    const list = current.parentElement;
    if (current.getBoundingClientRect().bottom > list.getBoundingClientRect().bottom)
      list.scrollTop = current.getBoundingClientRect().top - list.getBoundingClientRect().top;
  }
}
function pickTurn(number, seq, side) {
  turn = number; point = seq != null ? {key: 'seq', value: seq, side} : null; drawTimeline();
}
function pickTime(key, value) {
  if (!Number.isFinite(value) || value < 0 || (key === 'order' && (!Number.isInteger(value) || value < 1))) {
    byId('position').textContent = key === 'order' ? '请输入从 1 开始的整数事件序号。' : '请输入非负的时间值。'; return;
  }
  point = {key, value}; byId('clock').value = key; byId('time').value = value; drawTimeline();
  if (key === 'frame') {
    for (const track of byId('audio').querySelectorAll('audio[data-output]')) {
      if (Number.isFinite(track.duration)) track.currentTime = Math.min(value / 1000, track.duration);
    }
  }
}

function clearAudio() {
  for (const url of localAudio.splice(0)) URL.revokeObjectURL(url);
  byId('audio').replaceChildren();
}
async function addPlayer(div, side, i, name, data, version) {
  let url;
  if (data.pcm_b64) {
    const pcm = decodeOutputPcm(data);
    if (data.sha256_pcm) {
      const bytes = new Uint8Array(await crypto.subtle.digest('SHA-256', pcm));
      const hash = Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('');
      if (hash !== data.sha256_pcm) throw Error('音频字节与记录的 PCM 摘要不一致。');
    }
    if (version !== revision) return;
    url = wavOutput(data, pcm);
    localAudio.push(url);
  } else if (name === '输入录音' && side.archivedId && data.sha256_wav) {
    url = '/api/replay/runs/' + side.archivedId + '/input.wav';
  } else {
    div.append(make('p', '原始音频字节未随此报告保存。', 'subtle'));
    return;
  }
  const audio = make('audio');
  audio.controls = true;
  audio.preload = 'metadata';
  if (name === '输出录音') audio.dataset.output = '';
  audio.setAttribute('aria-label', sideName(side, i) + ' ' + name);
  audio.addEventListener('error', () => {
    audio.remove();
    div.append(make('p', '此处无法读取与摘要一致的音频字节。', 'flag'));
  }, {once:true});
  audio.src = url;
  div.append(audio);
}
function audioPanel(side, i) {
  const panel = make('article', undefined, 'evidence-side');
  panel.append(make('h3', sideName(side, i), 'side-title'));
  const metrics = make('dl', undefined, 'metric');
  for (const [key, name] of Object.entries(metricNames)) {
    const value = side.metrics[key], pair = make('div');
    const ref = value?.order ? '事件 ' + value.order : value?.seq ? '账本 #' + value.seq : value?.turn ? turnName(value.turn) : '';
    const time = Number.isFinite(value?.ms) ? value.ms + ' ms（运行起点）' : '时刻未采集';
    const delta = Number.isFinite(value?.delta) ? '收到输入后 ' + value.delta + ' ms' : '';
    pair.append(make('dt', name), make('dd', value ? [time, delta, ref, value.basis].filter(Boolean).join(' · ') : '未采集')); metrics.append(pair);
  }
  panel.append(metrics);
  if (side.interaction) panel.append(make('p', '交互虚拟时间与模拟播放端消费的样本可在证据时间线定位。扬声器和麦克风的声学指标单独显示。', 'subtle'));
  for (const [name, data] of [['输入录音',side.input], ['输出录音',side.output]]) {
    const div = make('div', undefined, 'recording'); div.append(make('strong', name, 'event-label'));
    if (!data) {
      const field = name === '输入录音' ? 'recording.input' : 'recording.output';
      const missing = side.missing?.find(item => item.field === field);
      div.append(make('p', ['未采集', missing?.reason].filter(Boolean).join(' · '), 'subtle'));
    } else {
      div.append(make('p', [sourceName(data.source), data.sample_rate_hz + ' Hz', data.samples + ' 样本',
        data.chunks != null && data.chunks + ' 块'].filter(Boolean).join(' · '), 'subtle'));
      if (data.sha256_pcm) div.append(make('p', 'PCM SHA-256 · ' + data.sha256_pcm, 'digest'));
      addPlayer(div, side, i, name, data, revision).catch(err => div.append(make('p', err.message, 'flag')));
    }
    panel.append(div);
  }
  panel.append(make('p', '听感评价 · 未采集', 'subtle'));
  if (side.output?.source === 'synthetic_fixture_tone')
    panel.append(make('p', '输出为 fixture 合成提示音，可核对帧和时序。真实语音听感未采集。', 'flag'));
  return panel;
}
function linkRun(id) {
  if (!runId.test(id)) throw Error('历史运行标识需要 32 位小写十六进制字符。');
  if (!entries.has(id)) entries.set(id, {run_id:id});
}
function fromHash() {
  const params = new URLSearchParams(location.hash.slice(1));
  let a = params.get('run'), b = params.get('compare');
  for (const key of [a, b].filter(Boolean)) linkRun(key);
  a ||= entries.keys().next().value;
  b ||= peer(a);
  return show(a, b);
}
async function init() {
  const version = revision;
  const data = await get('/api/experiments/runs');
  for (const run of data.runs) entries.set(run.run_id, run);
  if (version === revision) await fromHash();
  else setPicks(byId('run-a').value, byId('run-b').value);
}
window.addEventListener('hashchange', () => {
  try { fromHash(); } catch (err) { message(err.message, true); }
});
byId('lookup-runs').onsubmit = e => {
  e.preventDefault();
  const a = byId('id-a').value.trim(), b = byId('id-b').value.trim();
  try { linkRun(a); if (b) linkRun(b); show(a, b); } catch (err) { message(err.message, true); }
};
byId('run-a').onchange = e => show(e.target.value, peer(e.target.value));
byId('run-b').onchange = e => show(byId('run-a').value, e.target.value);
byId('turn').onchange = e => pickTurn(Number(e.target.value));
byId('clock').onchange = e => { byId('time').value = e.target.value === 'order' ? '1' : '0'; };
byId('seek').onclick = () => pickTime(byId('clock').value, byId('time').valueAsNumber);
byId('time').onkeydown = e => { if (e.key === 'Enter') byId('seek').click(); };
byId('import-report').onclick = () => byId('report-file').click();
byId('report-file').onchange = async e => {
  const files = [...e.target.files]; e.target.value = '';
  try {
    const added = [];
    for (const file of files) {
      const parsed = await openReport(JSON.parse(await file.text()));
      for (const side of parsed) added.push(['file-' + (++imported), {side, label:file.name + ' · ' + side.name}]);
    }
    if (!added.length) return;
    for (const [key, entry] of added) entries.set(key, entry);
    await show(added[0][0], added[1]?.[0]);
  } catch (err) { message('打开报告失败 · ' + err.message, true); }
};
setPicks('', '');
init().catch(err => message(err.message + '。可打开已导出的报告。', true));
