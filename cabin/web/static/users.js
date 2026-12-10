'use strict';

let userSnapshot = null, upload = null, outputUrl = null, inputUrl = null;
const awaitingInput = () => userSnapshot?.status === 'awaiting_input';

function clearUserResult() {
  userSnapshot = null;
  report = null;
  for (const id of ['result', 'human-live', 'audio-result']) el(id).hidden = true;
  el('utterance').value = '';
  const player = el('output-player');
  player.pause(); player.removeAttribute('src'); player.load();
  if (outputUrl) URL.revokeObjectURL(outputUrl);
  outputUrl = null;
}

function refreshMode() {
  const spec = catalog.users, mode = el('user-mode').value;
  const channel = spec.modes[mode].channel, audio = channel === 'audio';
  const selected = el('assistant').value;
  for (const option of el('user-channel').options) option.disabled = option.value !== channel;
  el('user-channel').value = channel;
  for (const option of el('assistant').options) {
    const item = spec.assistants[option.value];
    option.disabled = item.channel !== channel;
    option.textContent = item.label + (option.disabled ? '（仅' + spec.channels[item.channel] + '）' : '');
  }
  if (!spec.assistants[selected] || spec.assistants[selected].channel !== channel)
    el('assistant').value = Array.from(el('assistant').options).find(o => !o.disabled).value;
  el('dynamic-options').hidden = mode !== 'dynamic';
  el('script-panel').hidden = audio; el('script-library').hidden = audio;
  el('clip-panel').hidden = !audio;
  if (!audio) el('input-player').pause();
  el('channel').textContent = {
    dynamic: '用户策略产生文本，当前没有语音合成通道。',
    human: '键盘逐轮输入。此工作台未接入麦克风。',
    recording: '固定 WAV 仅接入能接收 PCM 的助手。',
  }[mode];
  el('run').textContent = {dynamic: '运行剧本', human: '开始真人对话', recording: '运行录音'}[mode];
  el('run').disabled = audio && el('clip').value === 'upload' && !upload?.info.available;
}

function displayClip() {
  const custom = el('clip').value === 'upload', player = el('input-player');
  el('upload-label').hidden = !custom;
  player.hidden = custom && !inputUrl;
  const src = custom ? inputUrl : '/assets/set-temperature.wav';
  if (src) player.src = src; else player.removeAttribute('src');
  el('clip-note').textContent = custom ?
    (upload ? (upload.info.available ? '已识别设温夹具 · ' + upload.info.sha256_pcm.slice(0, 12) : upload.info.reason) :
      '请选择 WAV。当前本地音频助手只识别示例录音的 PCM。') :
    '输入是合成设温语音。两个接口都接收同一段 PCM。';
  refreshMode();
}

async function checkUpload() {
  const file = el('wav').files[0];
  upload = null;
  if (inputUrl) URL.revokeObjectURL(inputUrl);
  inputUrl = null;
  displayClip();
  if (!file) return;
  try {
    if (file.size > catalog.users.max_wav_bytes) throw Error('WAV 超出 30 秒 PCM 与容器大小限制');
    const url = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.onerror = () => reject(Error('无法读取 WAV'));
      reader.readAsDataURL(file);
    });
    const encoded = url.slice(url.indexOf(',') + 1);
    const info = await api('/api/users/clip', {wav_base64: encoded});
    if (file !== el('wav').files[0]) return;
    upload = {encoded, info};
    inputUrl = URL.createObjectURL(file);
    displayClip();
  } catch (err) {
    if (file === el('wav').files[0]) el('clip-note').textContent = err.message;
  }
}

function updateRun(snapshot) {
  userSnapshot = snapshot;
  el('human-live').hidden = !awaitingInput();
  if (awaitingInput()) {
    showHuman(snapshot);
    status('等待第 ' + snapshot.observation.turn + ' 轮发言。');
    el('utterance').focus();
  } else if (snapshot.user.mode === 'recording') {
    showAudio(snapshot);
    status('录音试跑已结束。');
    el('audio-result').scrollIntoView({block: 'start'});
  } else {
    report = snapshot.report;
    render(report);
    status('已完成本次试跑。');
    el('result').scrollIntoView({block: 'start'});
  }
}

function selectedUserRequest() {
  const mode = el('user-mode').value;
  const user = {version: catalog.users.version, mode, channel: el('user-channel').value};
  const request = {user, assistant: el('assistant').value};
  if (mode === 'recording') {
    user.clip = el('clip').value;
    request.seat = el('seat').value;
    if (user.clip === 'upload') {
      if (!upload?.info.available) throw Error('请选择能被当前助手处理的 WAV');
      request.wav_base64 = upload.encoded;
    }
  } else {
    request.script = current();
    if (mode === 'dynamic') Object.assign(user, {preferences: el('persona').value,
      provider: el('provider').value, style: el('style').value});
  }
  return request;
}

async function startUserRun() {
  clearUserResult();
  updateRun(await api('/api/users/run', selectedUserRequest()));
}

async function compareUser() {
  const button = el('compare-user');
  button.disabled = true;
  try {
    const current = selectedUserRequest();
    const {user, assistant} = current;
    const seed = {user, assistant};
    if (user.mode === 'recording') {
      seed.seat = current.seat;
      seed.recording_id = 'set-temperature';
      if (user.clip === 'upload') {
        const response = await fetch('/api/experiments/recordings', {method: 'POST',
          headers: {'Content-Type': 'audio/wav'}, body: el('wav').files[0]});
        const info = await response.json();
        if (!response.ok) throw Error(info.error);
        seed.recording_id = info.id;
      }
    } else {
      if (user.mode === 'human') {
        if (userSnapshot?.status !== 'completed' || userSnapshot.user.mode !== 'human')
          throw Error('请先完成一次真人对话，再将实际输入带入实验。');
        seed.inputs = userSnapshot.inputs;
        seed.script = userSnapshot.report.config.script;
        seed.assistant = userSnapshot.assistant;
      } else {
        seed.script = (await api('/api/tasks/validate', current.script)).script;
      }
    }
    sessionStorage.setItem('cabin.experiment.selection.v1', JSON.stringify(seed));
    location.assign('/experiments#selection');
  } catch (err) { status(err.message, true); }
  finally { button.disabled = false; }
}

function showHuman(s) {
  const o = s.observation, d = o.dashboard, conversation = el('conversation');
  el('human-goal').textContent = '本次目标　' + s.script.passenger.goal;
  el('human-dash').textContent = '第 ' + o.turn + ' 轮　·　' + d.minute + ' 分钟　·　' + d.weather +
    '　·　电量 ' + d.battery_pct + '%　·　主驾 ' + d.driver_celsius + ' ℃　·　' +
    (d.destination || '未定目的地') + (o.senses.feels_warm ? '　·　感到热' : '') +
    (o.senses.needs_restroom ? '　·　想上厕所' : '');
  conversation.textContent = '';
  const names = new Set();
  for (const entry of o.history) {
    conversation.append(make('p', '我　' + entry.user), make('p', '助手　' + entry.assistant.text));
    for (const c of entry.assistant.cards) {
      names.add(c.name);
      conversation.append(make('p', '地点卡　' + c.name + ' · ' + c.minutes + ' 分钟 · ' + c.setting +
        ' · ' + (c.lodging === null ? '住宿待确认' : c.lodging ? '可留宿' : '当天往返'), 'event-note'));
    }
  }
  conversation.scrollTop = conversation.scrollHeight;
  const examples = [s.script.passenger.goal, '请把主驾空调设成20度。', '放点音乐吧。', '帮我给小林打个电话。'];
  for (const name of names) examples.push('【' + name + '】有什么好玩的？能不能住？', '我确认去【' + name + '】，开始导航吧。');
  if (d.destination) examples.push('我想上个厕所，前面找个地方停一下吧。', '路上找个充电站停一下吧。', '请暂停导航。', '请取消导航。');
  const menu = el('suggestion'); menu.textContent = ''; menu.add(new Option('选择一句填入输入框', ''));
  for (const value of examples) menu.add(new Option(value, value));
  const endings = catalog.policies[s.script.passenger.policy].endings;
  options(el('end-choice'), Object.fromEntries(endings.map(key => [key, catalog.endings[key]])));
  if (endings.includes('deferred')) el('end-choice').value = 'deferred';
}

async function sendHuman(end) {
  if (busy || !awaitingInput()) return;
  const text = el('utterance').value;
  if (!end && !text.trim()) { status('请先输入本轮发言。', true); el('utterance').focus(); return; }
  const s = userSnapshot, next = end ? {end: el('end-choice').value} : {text};
  busy = true; el('human-controls').disabled = true;
  try {
    const result = await api('/api/users/run', {script: s.script, user: s.user,
      assistant: s.assistant, inputs: [...s.inputs, next]});
    el('utterance').value = '';
    updateRun(result);
  } catch (err) { status(err.message, true); }
  finally {
    busy = false;
    el('human-controls').disabled = false;
    el('workspace').disabled = awaitingInput();
    if (awaitingInput()) el('utterance').focus();
  }
}

function showAudio(s) {
  const r = s.report, input = s.recording, out = el('audio-summary');
  const score = {matched: '设温匹配', unfulfilled: '设温未满足', unscored: '未评分', incomplete: '适配器未完成'};
  out.textContent = '';
  out.append(make('p', score[r.score.status], 'outcome-title ' + (r.score.status === 'matched' ? 'passed' : 'failed')),
    make('p', catalog.users.assistants[s.assistant].label + ' · ' + r.config.id + ' · ' +
      r.commits.length + ' 笔提交 · 主驾 ' + r.final_state.climate.driver + ' ℃ / 副驾 ' + r.final_state.climate.passenger + ' ℃', 'metrics'),
    make('p', '输入 PCM SHA-256　' + input.sha256_pcm, 'digest'),
    make('p', r.error || ('输出为夹具提示音 · ' + r.output_audio.chunks + ' 块 PCM'), 'hint'));
  const player = el('output-player');
  player.hidden = !r.output_audio.samples;
  if (!player.hidden) { outputUrl = wavOutput(r.output_audio); player.src = outputUrl; }
  const list = el('audio-events'); list.textContent = '';
  for (const e of r.timeline) list.append(make('li', e.kind + '　' + (e.name || e.text ||
    (e.response ? e.response.code || e.response.status : e.source || ''))));
  el('audio-result').hidden = false;
}

function initUsers() {
  const spec = catalog.users;
  options(el('user-mode'), spec.modes, 'dynamic'); options(el('user-channel'), spec.channels);
  options(el('assistant'), spec.assistants, 'outdoors'); options(el('provider'), spec.providers, 'rules');
  el('style').value = spec.default_style;
  if (location.hash === '#human') el('user-mode').value = 'human';
  el('compare-user').onclick = compareUser;
  el('user-mode').onchange = refreshMode;
  el('clip').onchange = displayClip; el('wav').onchange = checkUpload;
  el('send-turn').onclick = () => sendHuman(false); el('end-turn').onclick = () => sendHuman(true);
  el('suggestion').onchange = e => { if (e.target.value) el('utterance').value = e.target.value; el('utterance').focus(); };
  el('leave-live').onclick = () => { clearUserResult(); el('workspace').disabled = false; status('已返回配置。'); };
  for (const id of ['live-export', 'snapshot-export', 'audio-export']) el(id).onclick = () => {
    if (userSnapshot) download(userSnapshot.user.mode + '-snapshot.json', userSnapshot);
  };
  displayClip();
}
