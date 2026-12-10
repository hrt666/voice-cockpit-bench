'use strict';

// Both workbench pages play the mono PCM16 bytes actually returned by an adapter.
function decodeOutputPcm(audio) {
  if (audio.encoding !== 'pcm_s16le' || audio.sample_rate_hz !== 16000 || audio.channels !== 1 ||
      !Number.isSafeInteger(audio.samples) || audio.samples <= 0 || audio.samples > 480000 ||
      typeof audio.pcm_b64 !== 'string' || audio.pcm_b64.length !== 4 * Math.ceil(audio.samples * 2 / 3))
    throw Error('PCM 描述与编码长度不符');
  const pcm = Uint8Array.from(atob(audio.pcm_b64), c => c.charCodeAt(0));
  if (pcm.length !== audio.samples * 2) throw Error('PCM 样本数量不符');
  return pcm;
}

function wavOutput(audio, pcm = decodeOutputPcm(audio)) {
  const header = new ArrayBuffer(44), view = new DataView(header);
  const tag = (i, value) => Array.from(value).forEach((c, j) => view.setUint8(i + j, c.charCodeAt(0)));
  tag(0, 'RIFF'); view.setUint32(4, 36 + pcm.length, true); tag(8, 'WAVE'); tag(12, 'fmt ');
  view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, audio.channels, true);
  view.setUint32(24, audio.sample_rate_hz, true); view.setUint32(28, 2 * audio.sample_rate_hz, true);
  view.setUint16(32, 2, true); view.setUint16(34, 16, true); tag(36, 'data'); view.setUint32(40, pcm.length, true);
  return URL.createObjectURL(new Blob([header, pcm], {type: 'audio/wav'}));
}
