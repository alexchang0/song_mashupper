import Essentia from 'https://cdn.jsdelivr.net/npm/essentia.js@0.1.3/dist/essentia.js-core.es.js';
import { processOffline } from 'https://esm.sh/@soundtouchjs/audio-worklet@2.1.1';

const SAMPLE_RATE = 44100;
const MAX_EXCERPT = 30;
const PROCESSOR_URL = new URL('./soundtouch-processor.js', import.meta.url).href;
const notes = ['C', 'C♯', 'D', 'D♯', 'E', 'F', 'F♯', 'G', 'G♯', 'A', 'A♯', 'B'];
const noteAliases = { 'C#': 'C♯', Db: 'C♯', 'D#': 'D♯', Eb: 'D♯', 'F#': 'F♯', Gb: 'F♯', 'G#': 'G♯', Ab: 'G♯', 'A#': 'A♯', Bb: 'A♯' };
const tracks = { a: null, b: null };
let essentia = null;
let mixUrl = null;

const $ = (selector) => document.querySelector(selector);
const status = (message, error = false) => {
  $('#status').textContent = message;
  $('#status').classList.toggle('error', error);
};
const mixStatus = (message, error = false) => {
  $('#mix-status').textContent = message;
  $('#mix-status').classList.toggle('error', error);
};

for (const note of notes) {
  const option = new Option(note, note);
  $('#target-key').add(option);
}

function invalidate() {
  $('#analysis').hidden = true;
  $('#mixer').hidden = true;
  $('#output').hidden = true;
  for (const key of ['a', 'b']) {
    if (!tracks[key]) continue;
    tracks[key].excerpt = null;
    tracks[key].analysis = null;
    tracks[key].downbeatIndex = null;
    $(`#excerpt-label-${key}`).textContent = 'Excerpt needs to be selected again.';
  }
  if (mixUrl) URL.revokeObjectURL(mixUrl);
  mixUrl = null;
}

for (const key of ['a', 'b']) {
  const fileInput = $(`#file-${key}`);
  const player = $(`#source-player-${key}`);
  fileInput.addEventListener('change', () => {
    const file = fileInput.files?.[0];
    if (!file) return;
    if (file.size > 50 * 1024 * 1024) {
      status('Please choose a file smaller than 50 MB. The selected excerpt is processed in your browser.', true);
      fileInput.value = '';
      return;
    }
    if (tracks[key]?.sourceUrl) URL.revokeObjectURL(tracks[key].sourceUrl);
    const sourceUrl = URL.createObjectURL(file);
    tracks[key] = { file, sourceUrl, excerpt: null, analysis: null, downbeatIndex: null, clipUrl: null };
    player.src = sourceUrl;
    $(`#filename-${key}`).textContent = file.name;
    player.onloadedmetadata = () => {
      $(`#start-${key}`).max = Math.max(0, player.duration - 0.01).toFixed(2);
      $(`.select-excerpt[data-track="${key}"]`).disabled = false;
    };
    invalidate();
    status('Set the excerpt start for both songs, then analyze.');
    updateAnalyzeButton();
  });

  $(`.set-playhead[data-track="${key}"]`).addEventListener('click', () => {
    $(`#start-${key}`).value = Number(player.currentTime || 0).toFixed(1);
  });

  $(`.select-excerpt[data-track="${key}"]`).addEventListener('click', () => {
    const start = Number($(`#start-${key}`).value);
    const duration = player.duration;
    if (!tracks[key] || !Number.isFinite(duration) || !Number.isFinite(start) || start < 0 || start >= duration) {
      status(`Choose a valid start point for Song ${key.toUpperCase()}.`, true);
      return;
    }
    tracks[key].excerptRange = { start, end: Math.min(start + MAX_EXCERPT, duration) };
    tracks[key].excerpt = null;
    tracks[key].analysis = null;
    tracks[key].downbeatIndex = null;
    $(`#excerpt-label-${key}`).textContent = `Selected ${start.toFixed(1)}–${tracks[key].excerptRange.end.toFixed(1)} sec (${(tracks[key].excerptRange.end - start).toFixed(1)} sec).`;
    invalidateResultsOnly();
    updateAnalyzeButton();
    status('Excerpt selected. Choose the other song excerpt before analysis.');
  });
}

function invalidateResultsOnly() {
  $('#analysis').hidden = true;
  $('#mixer').hidden = true;
  $('#output').hidden = true;
  if (mixUrl) URL.revokeObjectURL(mixUrl);
  mixUrl = null;
}

function updateAnalyzeButton() {
  $('#analyze').disabled = !tracks.a?.excerptRange || !tracks.b?.excerptRange;
}

async function getEssentia() {
  if (essentia) return essentia;
  if (typeof window.EssentiaWASM !== 'function') throw new Error('Could not load the browser audio analysis engine. Reload the page and try again.');
  const wasmModule = await window.EssentiaWASM();
  essentia = new Essentia(wasmModule);
  return essentia;
}

async function decodeExcerpt(track) {
  const context = new AudioContext({ sampleRate: SAMPLE_RATE });
  try {
    const encoded = await track.file.arrayBuffer();
    const full = await context.decodeAudioData(encoded);
    const range = track.excerptRange;
    const length = Math.max(1, Math.round((range.end - range.start) * SAMPLE_RATE));
    const channels = Math.min(2, full.numberOfChannels);
    const offline = new OfflineAudioContext(channels, length, SAMPLE_RATE);
    const source = offline.createBufferSource();
    source.buffer = full;
    source.connect(offline.destination);
    source.start(0, range.start, range.end - range.start);
    const excerpt = await offline.startRendering();
    if (excerpt.length < SAMPLE_RATE) throw new Error('Each excerpt must be at least one second long.');
    return excerpt;
  } finally {
    await context.close();
  }
}

function monoSignal(buffer) {
  const left = buffer.getChannelData(0);
  if (buffer.numberOfChannels === 1) return new Float32Array(left);
  const right = buffer.getChannelData(1);
  const mono = new Float32Array(left.length);
  for (let i = 0; i < mono.length; i++) mono[i] = (left[i] + right[i]) * 0.5;
  return mono;
}

function vectorToArray(vector) {
  return Array.from(essentia.vectorToArray(vector));
}

function analyzeExcerpt(buffer) {
  const e = essentia;
  const signal = monoSignal(buffer);
  const input = e.arrayToVector(signal);
  let rhythm;
  let keyResult;
  try {
    rhythm = e.RhythmExtractor2013(input, 208, 'multifeature', 40);
    keyResult = e.KeyExtractor(input, true, 4096, 2048, 12, 3500, 60, 25, 0.2, 'bgate', SAMPLE_RATE);
    const beats = vectorToArray(rhythm.ticks).filter((time) => Number.isFinite(time) && time >= 0 && time < buffer.duration);
    const bpm = Number(rhythm.bpm);
    const rawKey = String(keyResult.key || '');
    const key = noteAliases[rawKey] || rawKey;
    const scale = String(keyResult.scale || '').toLowerCase();
    const strength = Number(keyResult.strength);
    return {
      beats,
      bpm: Number.isFinite(bpm) && bpm > 0 ? bpm : null,
      key: notes.includes(key) && ['major', 'minor'].includes(scale) ? `${key} ${scale[0].toUpperCase()}${scale.slice(1)}` : null,
      keyStrength: Number.isFinite(strength) ? strength : null,
    };
  } finally {
    input.delete();
    rhythm?.ticks?.delete?.();
    rhythm?.estimates?.delete?.();
    rhythm?.bpmIntervals?.delete?.();
    keyResult?.key?.delete?.();
    keyResult?.scale?.delete?.();
    keyResult?.strength?.delete?.();
  }
}

$('#analyze').addEventListener('click', async () => {
  if (!tracks.a?.excerptRange || !tracks.b?.excerptRange) return;
  $('#analyze').disabled = true;
  $('#analysis').hidden = true;
  $('#mixer').hidden = true;
  status('Loading analysis engine and decoding Song A…');
  try {
    await getEssentia();
    tracks.a.excerpt = await decodeExcerpt(tracks.a);
    status('Analyzing Song A, then decoding Song B…');
    tracks.a.analysis = analyzeExcerpt(tracks.a.excerpt);
    tracks.b.excerpt = await decodeExcerpt(tracks.b);
    status('Analyzing Song B…');
    tracks.b.analysis = analyzeExcerpt(tracks.b.excerpt);
    tracks.a.downbeatIndex = null;
    tracks.b.downbeatIndex = null;
    renderAnalysis('a');
    renderAnalysis('b');
    $('#analysis').hidden = false;
    setupMixControls();
    $('#mixer').hidden = false;
    status('Analysis complete. Click a beat marker in each timeline to choose its downbeat.');
    $('#analysis').scrollIntoView({ behavior: 'smooth', block: 'start' });
  } catch (error) {
    status(error.message || 'Analysis failed. Try another audio file or browser.', true);
  } finally {
    $('#analyze').disabled = false;
    updateAnalyzeButton();
  }
});

function renderAnalysis(key) {
  const track = tracks[key];
  const result = track.analysis;
  const card = $(`#analysis-${key}`);
  card.replaceChildren();
  const heading = document.createElement('h3');
  heading.textContent = `Song ${key.toUpperCase()} · ${track.file.name}`;
  card.append(heading);
  const audio = document.createElement('audio');
  audio.controls = true;
  audio.preload = 'metadata';
  if (track.clipUrl) URL.revokeObjectURL(track.clipUrl);
  track.clipUrl = URL.createObjectURL(new Blob([encodeWav(track.excerpt)], { type: 'audio/wav' }));
  audio.src = track.clipUrl;
  audio.id = `clip-player-${key}`;
  card.append(audio);
  const metrics = document.createElement('div');
  metrics.className = 'metrics';
  metrics.innerHTML = `<div><span>Estimated BPM</span><strong>${result.bpm ? result.bpm.toFixed(1) : 'Uncertain'}</strong></div><div><span>Estimated key</span><strong>${result.key || 'Uncertain'}</strong></div><div><span>Detected beats</span><strong>${result.beats.length}</strong></div>`;
  card.append(metrics);
  const controls = document.createElement('div');
  controls.className = 'song-controls';
  controls.innerHTML = `<label><span class="control-label">Tempo interpretation</span><select id="tempo-mode-${key}"><option value="detected">Detected</option><option value="half">Half-time</option><option value="double">Double-time</option><option value="custom">Manual BPM</option></select><small>Half/double changes the beat grid and source BPM.</small></label><label><span class="control-label">Source BPM</span><input id="bpm-${key}" type="number" min="30" max="300" step="0.1" value="${result.bpm ? result.bpm.toFixed(1) : 120}"></label><label><span class="control-label">Key for pitch processing (override estimate)</span><select id="source-key-${key}"></select><small>The estimated key remains shown above. This selection controls transposition.</small></label><label><span class="control-label">Phrase length</span><select id="phrase-${key}"><option value="8">2 bars · 8 beats</option><option value="16" selected>4 bars · 16 beats</option><option value="32">8 bars · 32 beats</option></select><small>Changes phrase boundaries only, not BPM.</small></label><button class="quiet clear-downbeat" data-track="${key}" type="button">Clear downbeat</button>`;
  card.append(controls);
  const keySelect = controls.querySelector(`#source-key-${key}`);
  keySelect.add(new Option('Unknown · leave unchanged', ''));
  for (const mode of ['Major', 'Minor']) for (const note of notes) keySelect.add(new Option(`${note} ${mode}`, `${note} ${mode}`));
  keySelect.value = result.key || '';
  const timeline = document.createElement('canvas');
  timeline.width = 1200;
  timeline.height = 104;
  timeline.className = 'timeline';
  timeline.setAttribute('aria-label', `Song ${key.toUpperCase()} beat timeline; click a beat marker to select the downbeat`);
  card.append(timeline);
  const summary = document.createElement('p');
  summary.id = `summary-${key}`;
  summary.className = 'hint timeline-summary';
  summary.textContent = 'Click a beat to select the downbeat; phrase boundaries follow the selected phrase length.';
  card.append(summary);
  const redraw = () => drawTimeline(key);
  audio.addEventListener('timeupdate', redraw);
  audio.addEventListener('seeked', redraw);
  audio.addEventListener('pause', redraw);
  audio.addEventListener('play', () => requestAnimationFrame(function tick() { redraw(); if (!audio.paused) requestAnimationFrame(tick); }));
  timeline.addEventListener('click', (event) => {
    if (!result.beats.length) return;
    const rect = timeline.getBoundingClientRect();
    const time = Math.max(0, Math.min(track.excerpt.duration, (event.clientX - rect.left) / rect.width * track.excerpt.duration));
    track.downbeatIndex = result.beats.reduce((best, beat, index) => Math.abs(beat - time) < Math.abs(result.beats[best] - time) ? index : best, 0);
    audio.currentTime = result.beats[track.downbeatIndex];
    drawTimeline(key);
  });
  controls.querySelector('.clear-downbeat').addEventListener('click', () => { track.downbeatIndex = null; drawTimeline(key); });
  const tempoMode = controls.querySelector(`#tempo-mode-${key}`);
  const bpmInput = controls.querySelector(`#bpm-${key}`);
  tempoMode.addEventListener('change', () => {
    const factor = { detected: 1, half: 0.5, double: 2, custom: null }[tempoMode.value];
    if (factor !== null && result.bpm) bpmInput.value = (result.bpm * factor).toFixed(1);
    updateMixDefault();
  });
  bpmInput.addEventListener('input', () => {
    tempoMode.value = 'custom';
    updateMixDefault();
  });
  controls.querySelector(`#phrase-${key}`).addEventListener('change', () => {
    drawTimeline('a');
    drawTimeline('b');
  });
  drawTimeline(key);
}

function drawTimeline(key) {
  const track = tracks[key];
  if (!track?.analysis) return;
  const canvas = $(`#analysis-${key} .timeline`);
  const ctx = canvas.getContext('2d');
  const width = canvas.width;
  const height = canvas.height;
  const duration = track.excerpt.duration;
  const selectedIndex = track.downbeatIndex;
  const phraseA = Number($('#phrase-a')?.value || 16);
  const phraseB = Number($('#phrase-b')?.value || 16);
  const phraseBeats = Math.max(phraseA, phraseB);
  const grid = selectedBeatGrid(key);
  const anchorTime = selectedIndex === null ? grid.beats[0] : track.analysis.beats[selectedIndex];
  const audio = $(`#clip-player-${key}`);
  ctx.clearRect(0, 0, width, height);
  ctx.fillStyle = '#101211';
  ctx.fillRect(0, 0, width, height);
  ctx.fillStyle = '#81877f';
  ctx.font = '13px monospace';
  ctx.fillText('0s', 8, height - 8);
  ctx.fillText(`${duration.toFixed(1)}s`, width - 58, height - 8);
  for (let i = 0; i < grid.beats.length; i++) {
    const time = grid.beats[i];
    const x = time / duration * width;
    const isDownbeat = i % 4 === 0;
    const isPhrase = i % phraseBeats === 0;
    ctx.strokeStyle = isPhrase ? '#d5f36a' : isDownbeat ? '#f4a261' : '#737a71';
    ctx.lineWidth = isPhrase ? 4 : isDownbeat ? 3 : 1.5;
    ctx.beginPath(); ctx.moveTo(x, isPhrase ? 8 : isDownbeat ? 20 : 37); ctx.lineTo(x, height - 20); ctx.stroke();
    if (i === 0) { ctx.fillStyle = '#f4a261'; ctx.beginPath(); ctx.arc(x, 13, 6, 0, Math.PI * 2); ctx.fill(); }
  }
  if (audio) {
    const x = audio.currentTime / duration * width;
    ctx.strokeStyle = '#fff'; ctx.lineWidth = 2; ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, height); ctx.stroke();
  }
  const summary = $(`#summary-${key}`);
  summary.textContent = selectedIndex === null
    ? `No manual downbeat selected; generation starts at the first interpreted beat (${anchorTime?.toFixed(2) ?? '—'} sec). Shared phrase boundaries every ${phraseBeats} beats map to the same output times after stretching.`
    : `Downbeat selected at ${anchorTime.toFixed(2)} sec · measures every 4 interpreted beats · shared phrase boundaries every ${phraseBeats} beats map to the same output times after stretching.`;
}

function selectedBeatGrid(key) {
  const track = tracks[key];
  const raw = track.analysis.beats;
  const detectedBpm = track.analysis.bpm;
  const chosenBpm = Number($(`#bpm-${key}`)?.value || detectedBpm);
  const anchor = track.downbeatIndex ?? 0;
  const ratio = detectedBpm && chosenBpm > 0 ? detectedBpm / chosenBpm : 1;
  if (ratio >= 1.7 && ratio <= 2.3) return { beats: raw.slice(anchor).filter((_time, i) => i % 2 === 0), interpretation: 'half-time' };
  if (ratio >= 0.43 && ratio <= 0.62) {
    const expanded = [];
    for (let i = 0; i < raw.length - 1; i++) expanded.push(raw[i], (raw[i] + raw[i + 1]) / 2);
    expanded.push(raw.at(-1));
    return { beats: expanded.slice(anchor * 2), interpretation: 'double-time' };
  }
  return { beats: raw.slice(anchor), interpretation: 'detected/custom' };
}

function setupMixControls() {
  const a = tracks.a.analysis;
  const b = tracks.b.analysis;
  $('#target-bpm').value = a.bpm && b.bpm ? ((a.bpm + b.bpm) / 2).toFixed(1) : String(a.bpm || b.bpm || 120);
  const likelyKey = a.key?.split(' ')[0] || b.key?.split(' ')[0] || 'C';
  $('#target-key').value = likelyKey;
  $('#output').hidden = true;
  drawTimeline('a');
  drawTimeline('b');
}

function updateMixDefault() {
  const a = Number($('#bpm-a')?.value);
  const b = Number($('#bpm-b')?.value);
  if (Number.isFinite(a) && Number.isFinite(b) && a > 0 && b > 0) $('#target-bpm').value = ((a + b) / 2).toFixed(1);
  for (const key of ['a', 'b']) if (tracks[key]?.analysis) drawTimeline(key);
}

for (const key of ['a', 'b']) {
  $(`#volume-${key}`).addEventListener('input', (event) => { $(`#volume-label-${key}`).value = `${Math.round(Number(event.target.value) * 100)}%`; });
}

function getSelectedRoot(key) {
  const value = $(`#source-key-${key}`).value;
  return value ? value.split(' ')[0] : null;
}

function semitoneShift(sourceKey, targetKey) {
  if (!sourceKey) return 0;
  const from = notes.indexOf(sourceKey);
  const to = notes.indexOf(targetKey);
  return ((to - from + 6 + 12) % 12) - 6;
}

async function stretchTrackBars(key, phraseCount, phraseBeats, targetBpm, pitchSemitones) {
  const track = tracks[key];
  const beats = selectedBeatGrid(key).beats;
  const firstBeat = 0;
  const barCount = phraseCount * (phraseBeats / 4);
  const targetBarDuration = 4 * 60 / targetBpm;
  const contextSeconds = 0.25;
  const chunks = [];
  for (let bar = 0; bar < barCount; bar++) {
    const beatIndex = firstBeat + bar * 4;
    const start = beats[beatIndex];
    const end = beats[beatIndex + 4];
    if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) throw new Error(`Song ${key.toUpperCase()} does not have enough detected beats for a complete phrase.`);
    // Include nearby audio so SoundTouch's WSOLA processor has material to
    // initialize its analysis windows. Trim the lead-in and tail after render.
    const contextStart = Math.max(0, start - contextSeconds);
    const contextEnd = Math.min(track.excerpt.duration, end + contextSeconds);
    const input = cropBuffer(track.excerpt, contextStart, contextEnd);
    const preRoll = start - contextStart;
    const playbackRate = (end - start) / targetBarDuration;
    if (playbackRate < 0.5 || playbackRate > 2) throw new Error(`Song ${key.toUpperCase()} needs more than a 2× tempo change. Choose a closer target BPM.`);
    const rendered = await processOffline({ input, processorUrl: PROCESSOR_URL, playbackRate, pitchSemitones });
    chunks.push(trimRenderedBar(rendered, preRoll, playbackRate, targetBarDuration));
    mixStatus(`Rendering Song ${key.toUpperCase()} · bar ${bar + 1} of ${barCount}…`);
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
  return chunks;
}

function trimRenderedBar(rendered, preRollSeconds, playbackRate, targetDuration) {
  const frames = Math.round(targetDuration * rendered.sampleRate);
  const first = Math.round((preRollSeconds / playbackRate) * rendered.sampleRate);
  const trimmed = new AudioBuffer({
    numberOfChannels: rendered.numberOfChannels,
    length: frames,
    sampleRate: rendered.sampleRate,
  });
  for (let channel = 0; channel < rendered.numberOfChannels; channel++) {
    const source = rendered.getChannelData(channel);
    const available = Math.max(0, Math.min(frames, source.length - first));
    if (available > 0) trimmed.copyToChannel(source.subarray(first, first + available), channel);
    // Context should normally leave enough rendered audio. If the processor
    // returns a few frames short, extend the final value instead of inserting
    // a brief run of silence at the end of this bar.
    if (available > 0 && available < frames) {
      const destination = trimmed.getChannelData(channel);
      destination.fill(source[first + available - 1], available);
    }
  }
  return trimmed;
}

function cropBuffer(source, startSeconds, endSeconds) {
  const first = Math.max(0, Math.floor(startSeconds * source.sampleRate));
  const last = Math.min(source.length, Math.ceil(endSeconds * source.sampleRate));
  const length = Math.max(1, last - first);
  const result = new AudioBuffer({ numberOfChannels: source.numberOfChannels, length, sampleRate: source.sampleRate });
  for (let ch = 0; ch < source.numberOfChannels; ch++) result.copyToChannel(source.getChannelData(ch).subarray(first, last), ch);
  return result;
}

function chunksToChannels(chunks, channels, totalFrames, framesPerChunk) {
  const output = Array.from({ length: channels }, () => new Float32Array(totalFrames));
  for (let index = 0; index < chunks.length; index++) {
    const chunk = chunks[index];
    const offset = index * framesPerChunk;
    for (let ch = 0; ch < channels; ch++) {
      const sourceChannel = chunk.getChannelData(Math.min(ch, chunk.numberOfChannels - 1));
      const count = Math.min(sourceChannel.length, framesPerChunk, totalFrames - offset);
      if (count > 0) output[ch].set(sourceChannel.subarray(0, count), offset);
    }
  }
  return output;
}

function normalizeTrack(channels) {
  let sum = 0;
  let count = 0;
  for (const channel of channels) for (const sample of channel) { sum += sample * sample; count++; }
  const rms = Math.sqrt(sum / Math.max(count, 1));
  if (rms < 1e-7) return;
  const gain = Math.min(4, 0.08 / rms);
  if (gain > 1) for (const channel of channels) for (let i = 0; i < channel.length; i++) channel[i] *= gain;
}

function mixAndLimit(channelsA, channelsB, volumeA, volumeB) {
  const length = Math.min(channelsA[0].length, channelsB[0].length);
  const channels = [new Float32Array(length), new Float32Array(length)];
  let peak = 0;
  for (let i = 0; i < length; i++) {
    const left = channelsA[0][i] * volumeA + channelsB[0][i] * volumeB;
    const right = channelsA[1][i] * volumeA + channelsB[1][i] * volumeB;
    channels[0][i] = left;
    channels[1][i] = right;
    peak = Math.max(peak, Math.abs(left), Math.abs(right));
  }
  const gain = peak > 0.98 ? 0.98 / peak : 1;
  if (gain < 1) for (const channel of channels) for (let i = 0; i < channel.length; i++) channel[i] *= gain;
  return channels;
}

function encodeWav(buffer) {
  const channels = buffer.numberOfChannels;
  const frames = buffer.length;
  const headerBytes = 44;
  const bytes = new ArrayBuffer(headerBytes + frames * channels * 2);
  const view = new DataView(bytes);
  const write = (offset, text) => { for (let i = 0; i < text.length; i++) view.setUint8(offset + i, text.charCodeAt(i)); };
  write(0, 'RIFF'); view.setUint32(4, bytes.byteLength - 8, true); write(8, 'WAVE'); write(12, 'fmt ');
  view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, channels, true);
  view.setUint32(24, buffer.sampleRate, true); view.setUint32(28, buffer.sampleRate * channels * 2, true);
  view.setUint16(32, channels * 2, true); view.setUint16(34, 16, true); write(36, 'data'); view.setUint32(40, frames * channels * 2, true);
  let offset = 44;
  const data = Array.from({ length: channels }, (_, ch) => buffer.getChannelData(ch));
  for (let i = 0; i < frames; i++) for (let ch = 0; ch < channels; ch++) {
    const sample = Math.max(-1, Math.min(1, data[ch][i]));
    view.setInt16(offset, sample < 0 ? sample * 32768 : sample * 32767, true);
    offset += 2;
  }
  return bytes;
}

$('#generate').addEventListener('click', async () => {
  const bpmA = Number($('#bpm-a').value);
  const bpmB = Number($('#bpm-b').value);
  const targetBpm = Number($('#target-bpm').value);
  if (![bpmA, bpmB, targetBpm].every((value) => Number.isFinite(value) && value >= 30 && value <= 300)) {
    mixStatus('Enter valid source and target BPM values from 30 to 300.', true);
    return;
  }
  const phraseA = Number($('#phrase-a').value);
  const phraseB = Number($('#phrase-b').value);
  const phraseBeats = Math.max(phraseA, phraseB);
  const beatsA = tracks.a.analysis.beats;
  const beatsB = tracks.b.analysis.beats;
  const barsA = Math.floor((selectedBeatGrid('a').beats.length - 1) / 4);
  const barsB = Math.floor((selectedBeatGrid('b').beats.length - 1) / 4);
  const phraseCount = Math.min(Math.floor(barsA / (phraseBeats / 4)), Math.floor(barsB / (phraseBeats / 4)));
  if (phraseCount < 1) {
    mixStatus(`The selected 30-second excerpts need at least one complete ${phraseBeats}-beat phrase after the chosen downbeat. Choose a shorter phrase length or a different excerpt.`, true);
    return;
  }
  $('#generate').disabled = true;
  $('#output').hidden = true;
  try {
    const targetKey = $('#target-key').value;
    const shiftA = semitoneShift(getSelectedRoot('a'), targetKey);
    const shiftB = semitoneShift(getSelectedRoot('b'), targetKey);
    const count = phraseCount * phraseBeats / 4;
    mixStatus('Stretching and pitch-shifting Song A…');
    const [chunksA, chunksB] = await Promise.all([
      stretchTrackBars('a', phraseCount, phraseBeats, targetBpm, shiftA),
      stretchTrackBars('b', phraseCount, phraseBeats, targetBpm, shiftB),
    ]);
    const framesPerBar = Math.round(4 * 60 / targetBpm * SAMPLE_RATE);
    const totalFrames = framesPerBar * count;
    const channelsA = chunksToChannels(chunksA, 2, totalFrames, framesPerBar);
    const channelsB = chunksToChannels(chunksB, 2, totalFrames, framesPerBar);
    normalizeTrack(channelsA);
    normalizeTrack(channelsB);
    const mixed = mixAndLimit(channelsA, channelsB, Number($('#volume-a').value), Number($('#volume-b').value));
    const outputBuffer = new AudioBuffer({ numberOfChannels: 2, length: totalFrames, sampleRate: SAMPLE_RATE });
    outputBuffer.copyToChannel(mixed[0], 0);
    outputBuffer.copyToChannel(mixed[1], 1);
    const wav = encodeWav(outputBuffer);
    if (mixUrl) URL.revokeObjectURL(mixUrl);
    mixUrl = URL.createObjectURL(new Blob([wav], { type: 'audio/wav' }));
    $('#mix-player').src = mixUrl;
    $('#download').href = mixUrl;
    $('#output-meta').textContent = `${(totalFrames / SAMPLE_RATE).toFixed(1)} sec · ${targetBpm.toFixed(1)} BPM · ${phraseCount} phrase${phraseCount === 1 ? '' : 's'} · ${phraseBeats} beats per phrase · ${targetKey}`;
    $('#output').hidden = false;
    mixStatus('Mashup ready. Both selected excerpts play simultaneously.');
    $('#output').scrollIntoView({ behavior: 'smooth', block: 'center' });
  } catch (error) {
    mixStatus(error.message || 'Could not generate the mashup.', true);
  } finally {
    $('#generate').disabled = false;
  }
});

window.addEventListener('beforeunload', () => {
  for (const key of ['a', 'b']) {
    if (tracks[key]?.sourceUrl) URL.revokeObjectURL(tracks[key].sourceUrl);
    if (tracks[key]?.clipUrl) URL.revokeObjectURL(tracks[key].clipUrl);
  }
  if (mixUrl) URL.revokeObjectURL(mixUrl);
});
