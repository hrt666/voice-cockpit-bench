'use strict';

const el = id => document.getElementById(id);
const statusText = {completed: '运行完成', failed: '运行失败', passed: '任务通过',
  unfulfilled: '任务未完成', review: '待复核', unscored: '未评分'};
const seats = {driver: '主驾', passenger: '副驾', unknown: '未知座位'};
const roles = {asr: 'ASR · 语音识别', llm: 'LLM · 对话与工具', tts: 'TTS · 输出音频', a2a: 'A2A · 原生音频'};
const adapterNames = {'fixture.clip-lookup': '本地标准转写', 'fixture.misheard-clip': '本地错听反例',
  'fixture.thermostat': '按指令设温', 'fixture.reply-only': '仅口头确认', 'fixture.low-tone': '低音提示',
  'fixture.high-tone': '高音提示', 'fixture.empty-output': '空输出协议反例', 'fixture.native-thermostat': '原生设温', 'fixture.claim-only': '原生仅确认'};
let catalog, assistantIdPattern, nextArm = 0, retry, busy = false, opening = 0;
const scenes = new Map();
let humanSelection = null;

function make(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}
function status(message, error = false) {
  el('status').textContent = message;
  el('status').dataset.error = String(error);
}
async function request(path, options) {
  const response = await fetch('/api/experiments/' + path, options);
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || ('HTTP ' + response.status));
  return body;
}
function selectField(parent, label, name, choices, selected) {
  const wrapper = make('label', label);
  const select = make('select');
  select.name = name;
  for (const [key, text] of Object.entries(choices)) select.add(new Option(text, key));
  if (selected && Object.hasOwn(choices, selected)) select.value = selected;
  wrapper.append(select);
  parent.append(wrapper);
  return select;
}
function selectScene() { return scenes.get(el('scene').value); }
function isAudio() { return selectScene().kind === 'audio'; }
function isInteraction() { return Boolean(selectScene().script?.interaction); }
function addScene(key, title, scene) {
  scenes.set(key, scene);
  el('scene').add(new Option(title, key));
}
function showRecording(key) {
  const record = catalog.recordings.find(item => item.id === key);
  if (!record) { el('wav-digest').textContent = ''; return; }
  el('wav-digest').textContent = (record.reason ? record.reason + ' ' : '') + (record.samples / record.sample_rate_hz).toFixed(2) + ' 秒 · PCM SHA-256 ' + record.sha256_pcm;
}
function recordings(key) {
  const prompt = new Option('请选择录音种子', '');
  prompt.disabled = true;
  el('recording').replaceChildren(prompt);
  for (const row of catalog.recordings) {
    const name = row.source === 'fixture' ? '内置 · 当前座位设温' : '导入 · ' + row.sha256_wav.slice(0, 12);
    el('recording').add(new Option(name, row.id));
  }
  el('recording').value = key;
  showRecording(el('recording').value);
}
function inputs() {
  if (isAudio()) {
    const record = catalog.recordings.find(r => r.id === el('recording').value);
    if (!record) throw Error('请重新选择录音种子或上传有效 WAV。');
    if (record.available === false) throw Error(record.reason);
    return Array.from(document.querySelectorAll('[name=seat]:checked'), item =>
      ({mode: 'fixed_wav', seat: item.value, recording_id: el('recording').value}));
  }
  if (el('text-mode').value === 'human') {
    if (!humanSelection || el('scene').value !== 'selection') throw Error('请选择由用户工作台带入的完整真人会话。');
    return [{mode: 'human', spec: humanSelection.user, inputs: humanSelection.inputs}];
  }
  const values = el('seeds').value.split(/[,，]/).map(s => s.trim());
  if (values.some(s => !/^\d+$/.test(s) || Number(s) > 2147483647)) throw new Error('用户种子须为 0 至 2147483647 的整数');
  const seeds = values.map(Number);
  if (new Set(seeds).size !== seeds.length) throw new Error('请移除重复的用户种子');
  const spec = {version: catalog.users.version, mode: 'dynamic', channel: 'text', provider: el('provider').value,
    preferences: el('persona').value, style: el('style').value};
  return seeds.map(seed => ({mode: 'dynamic', seed, spec}));
}
function validateAssistantIds() {
  const fields = Array.from(el('arms').querySelectorAll('[name=id], [name=preset]'));
  const ids = fields.map(field => field.value);
  const rules = catalog.assistant_ids;
  let firstError = '';
  for (const field of fields) {
    let error = '';
    if (field.name === 'id' && !assistantIdPattern.test(field.value)) error = rules.format_error;
    else if (ids.indexOf(field.value) !== ids.lastIndexOf(field.value)) error = rules.duplicate_error;
    field.setCustomValidity(error);
    field.setAttribute('aria-invalid', String(Boolean(error)));
    if (error && !firstError) firstError = error;
  }
  el('assistant-error').textContent = firstError;
  return !firstError;
}
function count() {
  let total = 0, message = '';
  try { total = inputs().length * el('arms').children.length; } catch (err) { message = err.message; }
  el('arm-count').textContent = message || (total + ' / ' + catalog.max_arms + ' 组');
  const idsValid = validateAssistantIds();
  el('run').disabled = busy || !idsValid || total < 1 || total > catalog.max_arms;
  el('add-arm').disabled = el('arms').children.length >= catalog.max_arms;
  for (const b of el('arms').querySelectorAll('.remove')) b.disabled = el('arms').children.length <= 1;
  return !el('run').disabled;
}
function addArm() {
  const index = ++nextArm, row = make('div', undefined, 'arm');
  const head = make('div', undefined, 'arm-head'), grid = make('div', undefined, 'grid');
  row.append(head, grid);
  const mode = isAudio() ? selectField(head, '助手类型', 'mode', {cascade: '级联 · ASR / LLM / TTS', native: '原生 · A2A'},
    el('arms').children.length === 1 ? 'native' : 'cascade') : null;
  if (!mode) {
    const choices = isInteraction() ? catalog.interaction_assistants : catalog.text_assistants;
    const names = Object.keys(choices);
    const preset = selectField(head, '文本助手', 'preset', choices, names[el('arms').children.length % names.length]);
    preset.setAttribute('aria-describedby', 'assistant-error');
  }
  const remove = make('button', '移除', 'remove');
  remove.type = 'button';
  remove.onclick = () => { row.remove(); count(); };
  head.append(remove);
  function stages() {
    grid.replaceChildren();
    const name = make('label', '配置标识'), id = make('input');
    id.name = 'id'; id.value = mode.value + '-' + index;
    id.setAttribute('aria-describedby', 'assistant-error');
    name.append(id); grid.append(name);
    const keys = mode.value === 'cascade' ? ['asr', 'llm', 'tts'] : ['a2a'];
    for (const role of keys) {
      const choices = Object.fromEntries(catalog.adapters[role].map(key => [key, adapterNames[key] || key]));
      selectField(grid, roles[role], role, choices);
    }
  }
  if (mode) { mode.onchange = () => { stages(); count(); }; stages(); }
  el('arms').append(row);
  count();
}
function configure() {
  const audio = isAudio(), scene = selectScene();
  el('fixed-input').hidden = !audio;
  el('text-input').hidden = audio;
  const interaction = isInteraction();
  if (interaction) {
    el('text-mode').value = 'dynamic'; el('provider').value = 'rules';
  }
  el('text-mode').disabled = interaction;
  el('provider').disabled = interaction;
  el('persona').disabled = interaction;
  el('style').disabled = interaction;
  const human = !audio && el('text-mode').value === 'human';
  el('dynamic-input').hidden = human;
  el('human-input').hidden = !human;
  el('human-note').textContent = humanSelection && el('scene').value === 'selection'
    ? '沿用真人会话中的 ' + humanSelection.inputs.length + ' 项实际输入，可更换被测助手。'
    : '完成真人会话后，使用「带入实验运行台」复用逐轮输入。';
  el('compatibility').textContent = audio
    ? '级联和原生 A2A 接收同一份 WAV。严格 A/B 还须保持同一场景和座位。'
    : interaction ? '合成确定性模式。乘员从剧本中的意图和话语选项插话，种子控制选项；内存接收端确认合成 PCM 的已播位置。'
    : '该剧本接收动态或真人文本用户。级联或原生 A2A 请选固定 WAV 场景。';
  if (!audio) el('seeds').value = String(scene.script.environment.seed);
  el('arms').replaceChildren(); nextArm = 0; addArm();
}
function assistant(row) {
  const value = name => row.querySelector('[name="' + name + '"]').value;
  if (!isAudio()) return {mode: 'text', id: value('preset')};
  const mode = value('mode'), result = {version: 1, mode, id: value('id')};
  for (const key of mode === 'cascade' ? ['asr', 'llm', 'tts'] : ['a2a']) result[key] = value(key);
  return result;
}
function timelineRow(e) {
  const virtual = e.data?.virtual_ms;
  if (virtual == null) return make('div',
    (e.elapsed_ms == null ? '顺序 ' + e.order : e.elapsed_ms + ' ms') + ' · ' + e.stage + ' · ' + e.kind +
    (e.turn == null ? '' : ' · 第 ' + e.turn + ' 轮') + (e.engine_seq == null ? '' : ' · 事件 #' + e.engine_seq), 'line');
  const d = e.data, item = make('details', undefined, 'line');
  const label = d.text || d.item_id || d.operation || d.step_id || '';
  item.append(make('summary', '#' + e.order + ' · 虚拟 ' + virtual + ' ms · ' + e.kind + ' ' + label), make('pre', json(d)));
  return item;
}
function openRun(id) {
  if (!/^[0-9a-f]{32}$/.test(id)) return status('请填写完整的 32 位 run ID。', true);
  if (location.hash === '#run=' + id) readRun(id);
  else location.hash = 'run=' + id;
}
function inputLabel(row) {
  if (row.user_mode === 'human') return '真人输入';
  const input = row.input || {};
  return input.seed !== undefined ? '种子 ' + input.seed : (seats[input.seat] || '固定录音');
}
function runRow(row, history) {
  const btn = make('button', undefined, history ? 'history-item' : 'result-row');
  btn.type = 'button'; btn.dataset.runId = row.run_id;
  btn.append(make('strong', row.assistant + ' · ' + inputLabel(row)), make('span',
    statusText[row.execution] + ' / ' + statusText[row.task] + ' · ' + (row.commits == null ? '提交记录缺失' : row.commits + ' 笔提交')),
    make('small', (history ? row.scenario + ' · ' : '') + row.run_id.slice(0, 12)));
  btn.onclick = () => openRun(row.run_id);
  return btn;
}
async function historyRows() {
  const {runs} = await request('runs');
  el('history').replaceChildren(...runs.map(r => runRow(r, true)));
  if (!runs.length) el('history').append(make('p', '尚无已保存的运行。', 'hint'));
}
async function run() {
  if (!count()) return;
  el('setup').disabled = true; busy = true;
  try {
    const config = {scenario: selectScene(), inputs: inputs(), assistants: Array.from(el('arms').children, assistant)};
    const key = JSON.stringify(config);
    if (!retry || retry.key !== key) retry = {key, id: crypto.randomUUID().replaceAll('-', '')};
    const n = config.inputs.length * config.assistants.length;
    status('正在运行 ' + n + ' 组实验…');
    const result = await request('runs', {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({request_id: retry.id, ...config})});
    retry = null;
    el('batch').hidden = false; el('batch-count').textContent = result.runs.length + ' 组';
    el('batch-rows').replaceChildren(...result.runs.map(row => runRow(row, false)));
    await historyRows(); openRun(result.runs[0].run_id);
    status('已保存 ' + result.runs.length + ' 次运行。');
  } catch (err) { status(err.message, true); }
  finally { el('setup').disabled = false; busy = false; count(); }
}
const json = value => JSON.stringify(value, null, 2);
async function readRun(id) {
  const version = ++opening;
  try {
    const r = await request('runs/' + id);
    if (version !== opening) return;
    el('report').hidden = false; el('run-id').value = r.run_id;
    el('open-replay').href = '/replay#run=' + r.run_id;
    el('download').href = '/api/experiments/runs/' + r.run_id;
    el('download').download = r.run_id + '.json';
    el('outcome').textContent = statusText[r.execution.status] + ' · ' + statusText[r.task.status];
    el('outcome').className = 'outcome-title ' + (r.execution.status === 'failed' || r.task.status === 'unfulfilled'
      ? 'failed' : (r.task.status === 'passed' ? 'passed' : 'review'));
    el('identity').textContent = r.config.scenario.title + ' / ' + r.config.assistant.id + ' · run ' + r.run_id +
      ' · batch ' + r.batch_id + ' · ' + r.created_at;
    el('comparison').textContent = r.comparison.strict_audio
      ? '固定 WAV · 相同对照键可作严格 A/B · ' + r.comparison.key
      : (r.comparison.kind === 'human_input' ? '真人文本输入 · 复用已完成的逐轮话语' : '动态用户种子 ' + r.config.user.seed + ' · 对话随助手变化');
    el('problems').replaceChildren(...r.errors.map(err => make('p', err.stage + ' · ' + err.message, 'failed')));
    el('commits').replaceChildren(...r.commits.map(c => make('div',
      '#' + c.seq + ' · ' + c.name + ' · ' + JSON.stringify(c.before) + ' → ' + JSON.stringify(c.changes), 'line')));
    if (!r.commits.length) el('commits').append(make('p', r.execution.status === 'failed' ? '报告未记录提交。' : '0 笔车机提交。', 'hint'));
    el('timeline').replaceChildren(...r.timeline.map(timelineRow));
    const finished = r.timeline.find(e => e.kind === 'interaction.finished');
    const candidates = r.timeline.filter(e => e.kind === 'candidates.published').flatMap(e => e.data.items);
    const ids = Object.values(finished?.data.visible_candidates || {}).flat();
    el('current-candidates').hidden = !ids.length;
    el('candidate-list').replaceChildren(...ids.map(id => {
      const c = candidates.findLast(item => item.id === id) || {};
      const fields = [c.name || id, id];
      if (c.rating != null) fields.push('评分 ' + c.rating);
      if (c.price_per_person != null) fields.push('人均 ' + c.price_per_person + ' 元');
      if (c.exit_distance_m != null) fields.push('距出口 ' + c.exit_distance_m + ' 米');
      if (c.local_specialty) fields.push('当地特色');
      return make('li', fields.join(' · '));
    }));
    el('recording-info').replaceChildren(make('pre', json(r.recording)), ...r.missing_data.map(m => make('p', m.field + ' · ' + m.reason, 'hint')));
    el('snapshot').textContent = json({config_sha256: r.config_sha256, config: r.config, task: r.task});
    status('已打开运行 ' + id + '。');
  } catch (err) { if (version === opening) { el('report').hidden = true; status(err.message, true); } }
}
async function initialize() {
  catalog = await request('catalog');
  assistantIdPattern = new RegExp('^(?:' + catalog.assistant_ids.pattern + ')$');
  addScene('audio', '固定 WAV · ' + catalog.audio_scene.title, {kind: 'audio', id: catalog.audio_scene.id});
  for (const script of catalog.tasks)
    addScene('task/' + script.id, '任务剧本 · ' + script.title, {kind: 'task', script});
  for (const key of Object.keys(localStorage).filter(key => key.startsWith('cabin.task.v1/'))) {
    try {
      const script = JSON.parse(localStorage.getItem(key));
      if (typeof script.title === 'string' && typeof script.environment?.seed === 'number')
        addScene(key, '已保存 · ' + script.title + ' · ' + key.slice(-8), {kind: 'task', script});
    } catch (_) { /* Ignore a damaged local draft. The server validates every selected script. */ }
  }
  recordings('set-temperature');
  for (const [id, label] of Object.entries(catalog.users.providers)) el('provider').add(new Option(label, id));
  el('persona').value = catalog.users.default_preferences; el('style').value = catalog.users.default_style;
  configure();
  if (location.hash === '#selection') {
    const raw = sessionStorage.getItem('cabin.experiment.selection.v1');
    if (raw) applySelection(JSON.parse(raw));
    sessionStorage.removeItem('cabin.experiment.selection.v1');
    window.history.replaceState(null, '', '/experiments');
  }
  el('setup').disabled = false;
  await historyRows(); status('配置就绪。');
  if (location.hash.startsWith('#run=')) await readRun(location.hash.slice(5));
}
function applySelection(seed) {
  if (seed.user.mode === 'recording') {
    const preset = catalog.audio_presets[seed.assistant];
    const row = el('arms').firstElementChild, mode = row.querySelector('[name=mode]');
    mode.value = preset.mode; mode.onchange();
    for (const [key, value] of Object.entries(preset)) {
      const field = row.querySelector('[name="' + key + '"]');
      if (field) field.value = value;
    }
    recordings(seed.recording_id);
    for (const seat of document.querySelectorAll('[name=seat]')) seat.checked = seat.value === seed.seat;
  } else {
    addScene('selection', '当前用户剧本 · ' + seed.script.title, {kind: 'task', script: seed.script});
    el('scene').value = 'selection'; el('text-mode').value = seed.user.mode;
    if (seed.user.mode === 'human') humanSelection = seed;
    else {
      el('persona').value = seed.user.preferences; el('style').value = seed.user.style;
      el('provider').value = seed.user.provider;
    }
    configure();
    el('arms').querySelector('[name=preset]').value = seed.assistant;
  }
  count();
}
el('scene').onchange = configure;
el('text-mode').onchange = configure;
el('setup').oninput = () => { if (catalog) count(); };
el('add-arm').onclick = addArm; el('run').onclick = run;
el('refresh').onclick = () => historyRows().catch(err => status(err.message, true));
el('lookup').onsubmit = e => { e.preventDefault(); openRun(el('run-id').value.trim()); };
el('recording').onchange = () => {
  const record = catalog.recordings.find(r => r.id === el('recording').value);
  showRecording(el('recording').value);
  count();
  if (record) status(record.available ? '已选择录音种子。' : record.reason, !record.available);
};
el('wav').onchange = async event => {
  const file = event.target.files[0]; if (!file) return;
  el('setup').disabled = true;
  el('recording').value = '';
  showRecording('');
  count();
  try {
    if (file.size > catalog.users.max_wav_bytes) throw new Error('WAV 超出该输入通道的大小限制');
    const info = await request('recordings', {method: 'POST', headers: {'Content-Type': 'audio/wav'}, body: file});
    if (!catalog.recordings.some(r => r.id === info.id)) catalog.recordings.push(info);
    recordings(info.id); status(info.available ? '已保存录音种子。' : info.reason, !info.available);
  } catch (err) { status(err.message + '。请重新选择录音种子或上传有效 WAV。', true); }
  finally { event.target.value = ''; el('setup').disabled = false; count(); }
};
window.onhashchange = () => {
  if (location.hash.startsWith('#run=')) readRun(location.hash.slice(5));
  else { ++opening; el('report').hidden = true; }
};
initialize().catch(err => status(err.message, true));
