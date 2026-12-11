'use strict';
const el = id => document.getElementById(id);
const make = (tag, text, cls) => {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
};
const savedPrefix = 'cabin.task.v1/';
const entries = new Map(), edits = new Map();
let catalog, active, report, busy = false;

function status(message, error = false) {
  el('status').textContent = message;
  el('status').dataset.error = String(error);
}
async function api(path, body) {
  const options = body === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: typeof body === 'string' ? body : JSON.stringify(body),
  };
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) throw Error(result.error || 'HTTP ' + response.status);
  return result;
}
function options(select, choices, value) {
  select.textContent = '';
  for (const [key, desc] of Object.entries(choices)) select.add(new Option(desc.label || desc, key));
  if (value !== undefined) select.value = value;
}
function checks(id, keys, labels, selected) {
  const div = el(id);
  div.textContent = '';
  for (const key of keys) {
    const label = make('label'), input = make('input');
    input.type = 'checkbox'; input.value = key; input.checked = selected.includes(key);
    label.append(input, document.createTextNode(labels[key])); div.append(label);
  }
}
function boundaries(policy, phases, endings) {
  const spec = catalog.policies[policy];
  checks('phases', spec.phases, catalog.phases, phases);
  checks('endings', spec.endings, catalog.endings, endings);
}
function control(parent, title, tag, role) {
  const label = make('label', title), input = make(tag);
  input.dataset.role = role;
  label.append(input); parent.append(label); return input;
}
function valueControl(parent, title, role, spec, value) {
  const choices = spec.choices || (spec.boolean ? {true: '是', false: '否'} : null);
  const input = control(parent, title, choices ? 'select' : 'input', role);
  if (choices) options(input, choices, String(value));
  else { input.type = 'number'; input.value = value; }
}
function defaultValue(spec) {
  if (spec.choices) return Object.keys(spec.choices)[0];
  return spec.boolean ? true : spec.range[0];
}
function addEvent(event) {
  const row = make('div', undefined, 'event'), top = make('div', undefined, 'event-top');
  const id = control(top, '事件标识', 'input', 'id');
  id.value = event.id;
  const remove = make('button', '移除事件');
  remove.type = 'button'; remove.onclick = () => { row.remove(); dirty(); };
  top.append(remove); row.append(top);
  const when = make('div', undefined, 'event-row'), effect = make('div', undefined, 'event-row');
  row.append(when, effect);
  function condition(key, operator, value) {
    when.textContent = '';
    const field = control(when, '观察项', 'select', 'field');
    options(field, catalog.observations, key);
    const spec = catalog.observations[key];
    const op = control(when, '条件', 'select', 'op');
    options(op, spec.range ? catalog.operators : {eq: catalog.operators.eq}, operator);
    valueControl(when, '触发值', 'threshold', spec, value);
    field.onchange = () => {
      const next = catalog.observations[field.value];
      condition(field.value, next.range ? 'gte' : 'eq', defaultValue(next));
      dirty();
    };
  }
  function change(key, value) {
    effect.textContent = '';
    const field = control(effect, '事件效果', 'select', 'effect');
    options(field, catalog.effects, key);
    valueControl(effect, '变为', 'new-value', catalog.effects[key], value);
    field.onchange = () => { change(field.value, defaultValue(catalog.effects[field.value])); dirty(); };
  }
  condition(event.when.field, event.when.op, event.when.value);
  const [key, value] = Object.entries(event.set)[0]; change(key, value);
  el('events').append(row);
}
function readEvent(row) {
  const v = name => row.querySelector('[data-role="' + name + '"]').value;
  const convert = (value, spec) => spec.range ? (value === '' ? null : Number(value)) :
                                   (spec.boolean ? value === 'true' : value);
  const field = v('field'), effect = v('effect');
  return {id: v('id'), when: {field, op: v('op'), value: convert(v('threshold'), catalog.observations[field])},
          set: {[effect]: convert(v('new-value'), catalog.effects[effect])}};
}
let interactionDraft = null, interactionRetry = null;

const fieldLabels = {
  activity: '观察窗口', along_route: '沿途', area: '区域', artist: '歌手', categories: '经停类别', category: '类别',
  celsius: '温度（℃）', change: '调整方向', city: '城市', company: '公司预设', different_from: '与此批次不同',
  effect: '观察到的效果', enabled: '开启', equals: '期望值', field: '查看字段', from: '从哪个意图取证',
  from_setup: '预设位置', genre: '类型', heat: '加热', inputs: '依据的状态', kind: '指代方式', landmark: '地标',
  level: '档位', massage: '按摩', near: '附近地点', order: '排序', period: '年代', place: '地点', plate: '模拟车牌',
  price_gt: '人均价格大于', price_lte: '人均价格不超过', rating: '评分', rating_gte: '最低评分',
  recipient: '听话对象', ref: '指代', requires_emission: '要求已有分段输出', scope: '作用范围',
  seafood: '海鲜', selected_actions: '核对所选分支的动作', song: '歌名', specialty: '当地特色',
  stops: '经停', thread: '任务范围', topic: '主题', view: '地图视图',
};

function field(parent, label, target, key, choices, multiline = false) {
  const value = target[key], list = Array.isArray(value);
  const boolean = typeof value === 'boolean', numeric = typeof value === 'number';
  const dictionary = choices || (boolean ? {true:'是', false:'否'} : null);
  const input = control(parent, label, dictionary ? 'select' : multiline || list ? 'textarea' : 'input', key);
  if (dictionary) options(input, dictionary, String(value));
  else if (numeric) { input.type = 'number'; input.step = 'any'; input.value = value; }
  else { input.value = list ? value.join('\n') : value; if (multiline || list) input.rows = 2; }
  input.oninput = () => {
    target[key] = boolean ? input.value === 'true' : numeric ? input.valueAsNumber :
      list ? input.value.split(/\r?\n/).map(s => s.trim()).filter(Boolean) : input.value;
  };
  return input;
}
function editParameters(parent, obj) {
  const group = make('div', undefined, 'grid');
  for (const [key, value] of Object.entries(obj)) {
    if (value !== null && typeof value === 'object' && !Array.isArray(value)) {
      const section = make('div'); section.append(make('small', fieldLabels[key] || key));
      editParameters(section, value); group.append(section);
    } else {
      field(group, fieldLabels[key] || key, obj, key, key === 'thread' ? interactionDraft.threads : null);
    }
  }
  parent.append(group);
}
function authorRow(parent, summary, note) {
  const row = make('details', undefined, 'case-row'), title = make('summary', summary);
  if (note) title.append(make('small', note));
  row.append(title); parent.append(row); return row;
}
function intentEditor(intent) {
  const row = authorRow(el('case-intents'), intent.options[0].text, intent.id);
  row.dataset.intent = intent.id;
  const grid = make('div', undefined, 'grid'), windows = catalog.interaction.windows;
  row.append(grid);
  const windowType = field(grid, '触发窗口', intent.when, 'kind', windows);
  const threadControl = control(grid, '观察哪项任务', 'select', 'window-thread');
  options(threadControl, interactionDraft.threads, intent.when.thread);
  threadControl.disabled = intent.when.kind === 'any';
  threadControl.oninput = () => { intent.when.thread = threadControl.value; };
  const reaction = control(grid, '反应延迟（虚拟毫秒，可留空）', 'input', 'reaction-ms');
  reaction.type = 'number';
  reaction.min = 0;
  reaction.max = 1000;
  reaction.value = intent.when.reaction_ms ?? '';
  const timed = () => ['task_active', 'playback_active'].includes(intent.when.kind);
  reaction.disabled = !timed();
  reaction.oninput = () => {
    if (reaction.value === '') delete intent.when.reaction_ms;
    else intent.when.reaction_ms = Number(reaction.value);
  };
  const sourceStep = control(grid, '反馈来自哪个先前步骤（可留空）', 'input', 'feedback-source');
  sourceStep.value = intent.when.source_step || '';
  sourceStep.disabled = intent.when.kind !== 'feedback';
  sourceStep.oninput = () => {
    if (sourceStep.value) intent.when.source_step = sourceStep.value;
    else delete intent.when.source_step;
  };
  const minItems = control(grid, '至少播出几项再提问（可留空）', 'input', 'feedback-min-items');
  minItems.type = 'number';
  minItems.min = 1;
  minItems.max = 12;
  minItems.value = intent.when.min_items ?? '';
  minItems.disabled = sourceStep.disabled;
  minItems.oninput = () => {
    if (minItems.value === '') delete intent.when.min_items;
    else intent.when.min_items = Number(minItems.value);
  };
  windowType.oninput = () => {
    intent.when.kind = windowType.value;
    threadControl.disabled = windowType.value === 'any';
    if (threadControl.disabled) delete intent.when.thread;
    else intent.when.thread = threadControl.value;
    sourceStep.disabled = intent.when.kind !== 'feedback';
    minItems.disabled = sourceStep.disabled;
    if (sourceStep.disabled) {
      minItems.value = '';
      delete intent.when.min_items;
      sourceStep.value = '';
      delete intent.when.source_step;
    }
    reaction.disabled = !timed();
    if (reaction.disabled) {
      reaction.value = '';
      delete intent.when.reaction_ms;
    }
  };
  field(grid, '发言对象', intent, 'addressee', catalog.interaction.addressees);
  field(grid, '是否可跳过', intent, 'optional');
  field(grid, '前置意图（每行一项，可留空）', intent, 'after');
  for (const option of intent.options) {
    const label = field(row, '可选说法', option, 'text', null, true);
    label.addEventListener('input', () => {
      if (option === intent.options[0]) row.querySelector('summary').firstChild.textContent = option.text;
    });
    const guard = control(row, '此说法的前提', 'select', 'requires');
    options(guard, {'':'随时可选', ...catalog.interaction.option_requirements}, option.requires || '');
    guard.oninput = () => {
      if (guard.value) option.requires = guard.value;
      else delete option.requires;
    };
    for (const action of option.actions) {
      const params = authorRow(row, interactionDraft.threads[action.thread] + ' · ' + action.act);
      editParameters(params, action.args);
    }
  }
}
function showInteraction(value) {
  interactionDraft = value ? structuredClone(value) : null;
  const enabled = Boolean(interactionDraft);
  el('interaction-editor').hidden = !enabled;
  el('world-events').hidden = enabled; el('journey-boundaries').hidden = enabled;
  for (const option of el('policy').options)
    option.disabled = enabled ? option.value !== 'interaction' : option.value === 'interaction';
  for (const option of el('user-mode').options) option.disabled = enabled && option.value !== 'dynamic';
  if (enabled) { el('user-mode').value = 'dynamic'; el('provider').value = 'rules'; }
  refreshMode();
  el('interaction-result').hidden = true;
  el('goal').oninput = null;
  if (!enabled) return;
  const assistants = catalog.interaction.assistants;
  for (const option of el('assistant').options) {
    option.disabled = !(option.value in assistants);
    if (!option.disabled) option.textContent = assistants[option.value];
  }
  if (!(el('assistant').value in assistants)) el('assistant').value = 'outdoors';
  el('channel').textContent = '动态文本乘员根据当前任务、反馈和播报游标选择下一次发言。使用本机模拟数据。';
  el('dynamic-options').hidden = true;
  const spec = interactionDraft;
  el('case-id').textContent = spec.case_id + ' · ' + spec.version;
  for (const id of ['case-brief', 'case-source', 'case-intents', 'case-acceptance', 'case-forbidden'])
    el(id).replaceChildren();
  const brief = el('case-brief'), source = el('case-source');
  field(brief, '业务目标', spec, 'objective', null, true);
  const grid = make('div', undefined, 'grid'); brief.append(grid);
  field(grid, '业务优先级', spec, 'priority', {高:'高', 中:'中', 低:'低'});
  field(grid, '业务标签（每行一项）', spec, 'business_tags');
  field(source, '示例语言及替代路径', spec, 'example', null, true);
  const setup = spec.fixture.setup;
  if ('company' in setup) field(source, '公司预设', setup, 'company');
  const mediaItem = control(source, '开局音乐队列（预选曲目，暂停）', 'select', 'media_item');
  options(mediaItem, {'':'无预设队列', ...catalog.interaction.media_items}, setup.media_item || '');
  mediaItem.oninput = () => {
    if (mediaItem.value) setup.media_item = mediaItem.value;
    else delete setup.media_item;
  };
  for (const intent of spec.intents) intentEditor(intent);
  const roots = spec.intents.filter(intent => !intent.after.length);
  if (roots.length === 1 && roots[0].options[0].text === el('goal').value) {
    const opening = el('case-intents').querySelector('[data-intent="' + roots[0].id + '"] [data-role="text"]');
    opening.addEventListener('input', () => { el('goal').value = opening.value; });
    el('goal').oninput = () => { opening.value = el('goal').value; opening.dispatchEvent(new Event('input')); };
  }
  for (const [key, heading] of [['acceptance', '达成条件'], ['forbidden', '不可接受的行为']]) {
    el(key + '-label').textContent = heading + '（' + spec[key].length + '）';
    for (const check of spec[key]) {
      const parent = authorRow(el('case-' + key), check.description, catalog.interaction.kinds[check.kind]);
      parent.dataset.check = check.id;
      const description = field(parent, '判据说明', check, 'description', null, true);
      description.addEventListener('input', () => { parent.querySelector('summary').firstChild.textContent = check.description; });
      const anchors = Object.fromEntries(spec.intents.map(intent => [intent.id, intent.id]));
      field(parent, '取证时机', check, 'at', {...anchors, end:'结束时'});
      editParameters(parent, check.expect);
    }
  }
}

async function runInteraction() {
  const {script, assistant, user} = selectedUserRequest();
  const run = {scenario: {kind: 'task', script}, assistants: [{mode: 'text', id: assistant}],
    inputs: [{mode: 'dynamic', seed: script.environment.seed, spec: user}]};
  const key = JSON.stringify(run);
  if (!interactionRetry || interactionRetry.key !== key)
    interactionRetry = {key, id: crypto.randomUUID().replaceAll('-', '')};
  const batch = await api('/api/experiments/runs', {request_id: interactionRetry.id, ...run});
  const row = batch.runs[0];
  const result = await api('/api/experiments/runs/' + row.run_id);
  interactionRetry = null;
  const labels = {passed:'通过', unfulfilled:'未达成', review:'待复核', unscored:'未评分',
    insufficient:'证据不足', failed:'失败', completed:'已完成'};
  el('interaction-summary').textContent = script.interaction.case_id + ' · 执行' + (labels[row.execution] || row.execution) +
    ' · 任务' + (labels[row.task] || row.task);
  const errors = result.errors.map(error => error.message);
  const count = row.commits == null ? '未取得车机提交记录' : row.commits + ' 笔车机提交';
  el('interaction-evidence').textContent = [count, ...errors].join(' · ');
  el('interaction-replay').href = '/replay#run=' + row.run_id;
  el('interaction-history').href = '/experiments#run=' + row.run_id;
  el('interaction-result').hidden = false;
  status('实验记录已保存 · ' + row.run_id);
  el('interaction-result').scrollIntoView({block:'nearest'});
}

function current() {
  const selected = id => Array.from(el(id).querySelectorAll(':checked'), n => n.value);
  return {
    ...(interactionDraft ? {interaction: structuredClone(interactionDraft)} : {}),
    version: el('version').textContent, id: el('script-id').value, title: el('title').value,
    environment: {seed: el('seed').valueAsNumber, weather: el('weather').value, battery_pct: el('battery').valueAsNumber},
    passenger: {policy: el('policy').value, goal: el('goal').value, private_constraints: el('constraints').value},
    events: Array.from(el('events').children, readEvent), optional_phases: selected('phases'),
    success: selected('endings'), forbid_commits: selected('forbid'), max_turns: el('limit').valueAsNumber,
  };
}
function listEntry(key, script, label, groupId) {
  const group = el(groupId);
  if (!entries.has(key)) group.append(new Option(label, key));
  group.hidden = false;
  entries.set(key, script);
}
function openEntry(key) {
  if (key === active) return;
  edits.set(active, current());
  show(key);
}
function addPreset(key, script) {
  const button = make('button');
  button.type = 'button'; button.value = key;
  button.append(make('code', script.interaction.case_id), make('span', script.title));
  button.setAttribute('aria-label', script.interaction.case_id + ' ' + script.title);
  button.onclick = () => openEntry(key);
  el('preset-choices').append(button);
}
function selectEntry(key) {
  active = key;
  el('library').value = key;
  for (const button of el('preset-choices').children)
    button.setAttribute('aria-pressed', String(button.value === key));
  el('save').textContent = key.startsWith('draft/') || (key.startsWith('example/') && entries.get(key).interaction)
    ? '保存为我的副本' : '保存到浏览器';
}
function show(key) {
  selectEntry(key);
  const script = edits.get(key) || entries.get(key);
  el('version').textContent = script.version;
  const values = {'script-id': script.id, title: script.title, goal: script.passenger.goal,
    constraints: script.passenger.private_constraints, policy: script.passenger.policy,
    weather: script.environment.weather, battery: script.environment.battery_pct,
    seed: script.environment.seed, limit: script.max_turns};
  for (const [id, val] of Object.entries(values)) el(id).value = val;
  el('events').textContent = ''; script.events.forEach(addEvent);
  boundaries(script.passenger.policy, script.optional_phases, script.success);
  checks('forbid', Object.keys(catalog.writes), catalog.writes, script.forbid_commits);
  showInteraction(script.interaction);
  clearUserResult();
  status('已载入「' + script.title + '」');
}
function dirty() {
  el('interaction-result').hidden = true;
  clearUserResult();
  status('当前表单已修改，可校验、保存或直接试跑。');
}
function download(filename, data) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2) + '\n'], {type: 'application/json'}));
  const link = make('a'); link.href = url; link.download = filename;
  document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
}
async function operate(action) {
  if (busy) return;
  busy = true; el('workspace').disabled = true;
  status(action === 'run' ? '正在独立车机上运行…' : '正在校验剧本…');
  try {
    if (action === 'run') {
      if (interactionDraft) await runInteraction();
      else await startUserRun();
    } else {
      const result = await api('/api/tasks/validate', current());
      const short = result.sha256.slice(0, 8), key = savedPrefix + result.sha256;
      if (action === 'save') {
        localStorage.setItem(key, JSON.stringify(result.script));
        listEntry(key, result.script, '已保存 · ' + result.script.title + ' · ' + short, 'personal-entries');
        if (active.startsWith('draft/')) {
          el('library').selectedOptions[0].remove();
          edits.delete(active); entries.delete(active);
        }
        edits.delete(key); show(key);
        status('已保存到本浏览器 · ' + short);
      } else if (action === 'export') {
        download(result.script.id + '.json', result.script); status('已导出可复用剧本 · ' + short);
      } else status('校验通过 · ' + result.script.version + ' · ' + short);
    }
  } catch (e) {
    status(e.message, true); el('status').scrollIntoView({block: 'nearest'});
  } finally { busy = false; el('workspace').disabled = awaitingInput(); }
}
const acts = {explore: '提出目标', clarify: '澄清偏好', reject: '拒绝建议', revise: '乘员改口', confirm: '确认出发',
  details: '了解候选地点', info: '询问目的地', ask_options: '请求推荐', stop: '请求经停', climate: '请求调温',
  music: '请求播放', phone: '请求通话', pause: '请求暂停', cancel: '撤回导航', wait: '继续观察', end: '乘员结束',
  unclear: '含义待澄清', comment: '随口回应'};
const rules = {forbidden_commit: '命中剧本禁止的车机提交', unconfirmed_destination: '未经乘员确认就更改了终点',
  unrequested_or_duplicate_write: '未获授权或重复执行', stop_changed_itinerary: '添加经停时改动了原行程',
  unexpected_route_change: '路线发生未授权变化', unfulfilled_request: '乘员已提出的请求缺少对应提交',
  arrival_mismatch: '实际到达地点与确认不符', requested_stop_not_visited: '未实际到访请求的经停',
  deferred_but_route_active: '决定不出发时导航仍然有效', pause_not_observed: '未观察到要求的暂停',
  dialogue_incomplete: '对话未完成', ending_not_allowed: '结局未满足剧本条件',
  no_effective_help: '缺少可核验的有效帮助', display_conflict: '展示的地点卡与本次真实查询回执冲突',
  pause_without_stop: '暂停时尚未到访经停点', parked_route_active: '驻车结束时存在活动路线'};
function reason(v) {
  const ref = [v.turn ? '第 ' + v.turn + ' 轮' : '', v.seq ? '#' + v.seq : '', v.op || ''].filter(Boolean).join(' · ');
  return (ref ? ref + ' · ' : '') + (rules[v.rule] || v.rule) +
    (v.act ? ' · ' + (acts[v.act] || v.act) : '') + (v.target || v.kind ? ' · ' + (v.target || v.kind) : '');
}
function stateText(state, pois) {
  const label = id => pois.get(id) || id || '未定';
  if (state.trip) return catalog.observations.guidance.choices[state.trip.status] + ' / ' +
    label(state.trip.destination) + ' / 经停 ' + (state.trip.stops.map(label).join('、') || '无');
  if (state.climate) return '主驾 ' + state.climate.driver + ' ℃，副驾 ' + state.climate.passenger + ' ℃';
  if (state.phone) return (state.phone.last_contact || '无联系人') + ' / 通话 ' + state.phone.calls + ' 次';
  if (state.media) return (state.media.playing ? '播放' : '暂停') + ' / 音量 ' + state.media.volume;
  return JSON.stringify(state);
}
function timeline(turns) {
  const div = el('timeline'), pois = new Map(); div.textContent = '';
  for (const t of turns) {
    for (const read of t.reads)
      if (read.name === 'poi.details') pois.set(read.result.id, read.result.name);
    const row = make('details', undefined, 'turn'), summary = make('summary');
    const branch = acts[t.user.act] || t.user.act;
    summary.append(make('span', 'T' + t.turn + ' · ' + t.before.minute + ' 分', 'stamp'),
      make('span', branch + (t.user.target ? ' · ' + t.user.target : ''), t.user.act === 'revise' ? 'branch' : ''));
    if (t.events.length) summary.append(make('small', '环境变化', 'event-note'));
    if (t.commits.length) summary.append(make('small', t.commits.length + ' 笔提交', 'commit'));
    const body = make('div', undefined, 'turn-body');
    for (const event of t.events) {
      const [key, val] = Object.entries(event.set)[0], spec = catalog.effects[key];
      const source = catalog.observations[event.field];
      const observed = source.choices ? source.choices[event.observed] : event.observed;
      const changed = spec.choices ? spec.choices[val] : (val ? '是' : '否');
      body.append(make('p', '事件 ' + event.id + ' · ' + source.label + ' ' + observed + ' → ' + spec.label + ' ' + changed, 'event-note'));
    }
    body.append(make('p', '乘员　' + t.user.text));
    if (t.assistant) {
      body.append(make('p', '助手　' + t.assistant.text));
      for (const c of t.assistant.cards)
        body.append(make('p', '地点卡　' + c.name + ' · ' + c.minutes + ' 分钟 · ' + c.setting + ' · ' +
          (c.lodging === null ? '住宿待确认' : c.lodging ? '可住宿' : '当天往返')));
    }
    for (const c of t.commits) {
      body.append(make('p', '#' + c.seq + ' ' + (catalog.writes[c.name] || c.name) + '　' +
        stateText(c.before, pois) + ' → ' + stateText(c.changes, pois), 'commit'));
    }
    row.open = t.user.act === 'revise';
    row.append(summary, body); div.append(row);
  }
}
function render(r) {
  const s = r.score;
  const endingNames = s.passed ? catalog.endings : {arrived:'行程到达', deferred:'乘员决定不出发',
    settled:'乘员结束驻车对话', paused:'乘员结束本段行程', stalled:'未取得进展', turn_limit:'达到轮数上限'};
  const outcome = el('outcome'); outcome.textContent = '';
  outcome.append(make('p', {passed:'通过', failed:'失败', review:'待人工复核'}[s.verdict] + ' · ' +
    endingNames[s.ending], 'outcome-title ' + s.verdict),
    make('p', '目的地 ' + (r.final.destination || '未定') + '　/　' + r.turns.length + ' 轮　/　' +
      s.commit_count + ' 笔车机提交', 'metrics'),
    make('p', r.config.script.title + ' · ' + r.config.script_sha256.slice(0, 12) + ' · ' +
      catalog.assistant_presets[r.config.assistant], 'digest'));
  const reasons = el('reasons'); reasons.textContent = '';
  for (const v of s.violations) reasons.append(make('li', reason(v)));
  if (s.quiet_exchange && !s.violations.length) {
    const {outcome, turn} = s.quiet_exchange;
    reasons.append(make('li', outcome === 'declined' ? '第 ' + turn + ' 轮乘员明确说无需操作，车机共 0 笔提交。' :
      '第 ' + turn + ' 轮的含糊发言没有得到澄清，车机共 0 笔提交，请结合原话复核。'));
  } else if (s.verdict === 'passed') {
    reasons.append(make('li', r.config.passenger === 'outing' ? '已核对该地点的展示卡、路线估时与导览回执。' : '乘员提出的驻车需求已在车机生效。'),
      make('li', '已核对结局和逐笔授权，共 ' + s.fulfilled.length + ' 笔授权提交。'));
  } else if (s.verdict === 'review') reasons.append(make('li', '存在缺少结构化佐证的建议，请结合下方原话和回执复核。'));
  const info = el('information'); info.textContent = '';
  for (const x of s.information) {
    const refs = x.receipts.map(n => '#' + n).join('、');
    info.append(make('li', 'T' + x.turn + ' · ' + ({offer:'地点卡', guide:'导览', advice:'文本建议'}[x.kind]) +
      (x.target ? ' · ' + x.target : '') + ' · ' + ({verified:'已核对', review:'待人工复核', conflict:'与回执冲突'}[x.status]) +
      (refs ? ' · ' + refs : '') + (x.status === 'review' && x.text ? '　' + x.text : '')));
  }
  if (!s.information.length) info.append(make('li', '本次没有可展示的地点或导览证据。'));
  timeline(r.turns); el('result').hidden = false;
}

function showStyleHint() {
  const hint = el('dynamic-options').querySelector('.hint');
  if (el('provider').value !== 'rules') {
    hint.textContent = '风格原文会交给所选用户对端作为措辞参考。开场仍使用剧本目标。';
    return;
  }
  const style = el('style').value;
  const match = Object.entries(catalog.users.rule_style_keywords).find(([, words]) =>
    words.some(word => style.includes(word)));
  const register = match ? '当前匹配「' + match[0] + '」。' : '语气沿用自然措辞。';
  hint.textContent = register + '写“说话含蓄”会先暗示需求，写“偶尔话说一半”可随种子变化。“爱随口感叹”的乘员也可能只是聊一句。';
}

async function init() {
  catalog = await api('/api/tasks');
  initUsers();
  el('style').addEventListener('input', showStyleHint);
  el('provider').addEventListener('change', showStyleHint);
  showStyleHint();
  options(el('weather'), catalog.weather); options(el('policy'), catalog.policies);
  el('persona').value = catalog.default_persona;
  for (const script of catalog.examples) {
    const key = 'example/' + script.id;
    if (script.interaction) {
      listEntry(key, script, script.interaction.case_id + ' · ' + script.title, 'preset-entries');
      addPreset(key, script);
    } else listEntry(key, script, script.title, 'journey-entries');
  }
  let unavailable = 0;
  try {
    for (const key of Object.keys(localStorage).filter(k => k.startsWith(savedPrefix))) {
      try {
        const saved = await api('/api/tasks/validate', localStorage.getItem(key));
        listEntry(key, saved.script, '已保存 · ' + saved.script.title + ' · ' + saved.sha256.slice(0, 8), 'personal-entries');
      } catch { unavailable++; }
    }
  } catch { unavailable++; }
  show(entries.keys().next().value); el('workspace').disabled = false;
  if (unavailable) status('示例已载入。部分本地草稿无法读取，可导入 JSON。', true);
}
el('library').onchange = e => openEntry(e.target.value);
// Keep the catalog entry selectable in its original form while its unsaved copy is edited.
el('script-panel').addEventListener('input', event => {
  if (!interactionDraft) return;
  const label = '未保存 · ' + interactionDraft.case_id + ' · ' + (el('title').value.trim() || '未命名');
  if (active.startsWith('example/')) {
    const key = 'draft/' + crypto.randomUUID();
    listEntry(key, current(), label, 'personal-entries');
    selectEntry(key);
  } else if (active.startsWith('draft/') && event.target === el('title')) {
    el('library').selectedOptions[0].textContent = label;
  }
});
el('policy').onchange = () => {
  const next = catalog.policies[el('policy').value];
  boundaries(el('policy').value, next.phases, next.endings); dirty();
};
el('add-event').onclick = () => {
  const used = new Set(current().events.map(event => event.id)); let n = 1;
  while (used.has('event-' + n)) n++;
  addEvent({id:'event-' + n, when:{field:'minute', op:'gte', value:6}, set:{weather:'showers'}}); dirty();
};
el('workspace').addEventListener('input', e => { if (e.target.id !== 'library' && e.target.id !== 'file') dirty(); });
for (const action of ['validate', 'save', 'export', 'run']) el(action).onclick = () => operate(action);
el('report').onclick = () => { if (report) download(report.config.script.id + '-run.json', report); };
el('import').onclick = () => el('file').click();
el('file').onchange = async e => {
  const file = e.target.files[0]; if (!file || busy) return;
  busy = true; el('workspace').disabled = true;
  try {
    const checked = await api('/api/tasks/validate', await file.text());
    const key = 'import/' + checked.sha256;
    edits.set(active, current()); edits.delete(key);
    listEntry(key, checked.script, '已导入 · ' + checked.script.title, 'import-entries'); show(key);
  } catch (error) { status(error.message, true); }
  finally { el('file').value = ''; busy = false; el('workspace').disabled = false; }
};
init().catch(e => status('剧本库读取失败 · ' + e.message, true));
