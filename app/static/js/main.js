const form = document.querySelector('#upload-form');
const statusLine = document.querySelector('#status');
const button = document.querySelector('#analyze-button');
const resultSection = document.querySelector('#results');
const mashupSection = document.querySelector('#mashup-section');
const mashupForm = document.querySelector('#mashup-form');
const mashupButton = document.querySelector('#generate-button');
const mashupStatus = document.querySelector('#mashup-status');
const previewButton = document.querySelector('#preview-alignment');
const alignmentStatus = document.querySelector('#alignment-status');
const files = { a: null, b: null };
const previousUrls = {};
const previewUrls = {};
const segments = { a: [], b: [] };
let mashupUrl = null;
let analyses = null;
let previewTimer = null;
const timelines = { a: { alignment: null, selectedBeat: null, excerptStart: 0 }, b: { alignment: null, selectedBeat: null, excerptStart: 0 } };
const pitchNames = ['C', 'C♯', 'D', 'D♯', 'E', 'F', 'F♯', 'G', 'G♯', 'A', 'A♯', 'B'];

for (const key of ['a', 'b']) {
  const select = document.querySelector(`#source-key-${key}`);
  for (const mode of ['Major', 'Minor']) {
    for (const pitch of pitchNames) {
      const option = document.createElement('option');
      option.value = `${pitch} ${mode}`;
      option.textContent = `${pitch} ${mode}`;
      select.append(option);
    }
  }
}

function invalidateAnalysis() {
  analyses = null;
  resultSection.hidden = true;
  mashupSection.hidden = true;
  document.querySelector('#mashup-output').hidden = true;
  if (mashupUrl) URL.revokeObjectURL(mashupUrl);
  mashupUrl = null;
  for (const key of ['a', 'b']) {
    timelines[key] = { alignment: null, selectedBeat: null, excerptStart: 0 };
    document.querySelector(`#manual-downbeat-${key}`).value = '';
  }
}

function invalidateAfterSegmentEdit() {
  if (!analyses) return;
  invalidateAnalysis();
  statusLine.textContent = 'Excerpt selection changed. Analyze the selected excerpts again before generating a mashup.';
}

for (const [id, key] of [['song-a', 'a'], ['song-b', 'b']]) {
  document.querySelector(`#${id}`).addEventListener('change', (event) => {
    const file = event.target.files[0];
    if (!file) return;
    files[key] = file;
    segments[key] = [];
    document.querySelector(`#name-${key}`).textContent = file.name;
    document.querySelector(`#segment-file-name-${key}`).textContent = file.name;
    const player = document.querySelector(`#segment-player-${key}`);
    if (previewUrls[key]) URL.revokeObjectURL(previewUrls[key]);
    previewUrls[key] = URL.createObjectURL(file);
    player.src = previewUrls[key];
    player.onloadedmetadata = () => {
      document.querySelector(`#segment-start-${key}`).max = player.duration.toFixed(2);
      renderSegments(key);
    };
    document.querySelector('#segment-selection').hidden = !(files.a || files.b);
    renderSegments(key);
    invalidateAnalysis();
    updateSegmentStatus();
    statusLine.textContent = 'Files changed. Choose one excerpt from each song before analysis.';
  });
}

function renderSegments(key) {
  const list = document.querySelector(`#segment-list-${key}`);
  const excerpt = segments[key][0];
  list.textContent = excerpt
    ? `Selected excerpt: ${excerpt.start.toFixed(2)}–${excerpt.end.toFixed(2)} sec. Choose another start to replace it.`
    : 'No excerpt selected.';
  const player = document.querySelector(`#segment-player-${key}`);
  const selectButton = document.querySelector(`#add-segment-${key}`);
  selectButton.disabled = !files[key] || !Number.isFinite(player.duration);
  selectButton.textContent = excerpt ? 'Replace excerpt' : 'Use excerpt (up to 30 sec)';
}

function updateSegmentStatus() {
  const status = document.querySelector('#segment-status');
  const countA = segments.a.length;
  const countB = segments.b.length;
  button.disabled = !files.a || !files.b || countA !== 1 || countB !== 1;
  if (!files.a || !files.b) status.textContent = 'Choose both songs, then select one excerpt from each before analysis.';
  else if (!countA || !countB) status.textContent = 'Select one excerpt from each song. Only these excerpts will be analyzed and mixed together.';
  else status.textContent = 'Both excerpts are ready for analysis and mashup.';
}

for (const key of ['a', 'b']) {
  const player = document.querySelector(`#segment-player-${key}`);
  document.querySelector(`#mark-start-${key}`).addEventListener('click', () => {
    document.querySelector(`#segment-start-${key}`).value = Number(player.currentTime).toFixed(2);
  });
  document.querySelector(`#add-segment-${key}`).addEventListener('click', () => {
    const start = Number(document.querySelector(`#segment-start-${key}`).value);
    const duration = player.duration;
    if (!Number.isFinite(start) || !Number.isFinite(duration) || start < 0 || start >= duration) {
      document.querySelector('#segment-status').textContent = `Choose a valid ${key === 'a' ? 'Song A' : 'Song B'} start point before the end of the song.`;
      return;
    }
    const end = Math.min(start + 30, duration);
    segments[key] = [{ start, end }];
    invalidateAfterSegmentEdit();
    renderSegments(key);
    updateSegmentStatus();
  });
}

function appendSegments(body) {
  body.set('segments_a', JSON.stringify(segments.a));
  body.set('segments_b', JSON.stringify(segments.b));
}

function metric(label, value) {
  return `<div class="metric"><span>${label}</span><span>${value}</span></div>`;
}

function renderCard(target, analysis, file, key) {
  const card = document.querySelector(target);
  card.replaceChildren();
  const title = document.createElement('h3');
  title.textContent = analysis.filename;
  card.append(title);
  if (previousUrls[key]) URL.revokeObjectURL(previousUrls[key]);
  previousUrls[key] = URL.createObjectURL(file);
  const excerptStart = analysis.excerpt_start_seconds || 0;
  const excerptEnd = analysis.excerpt_end_seconds ?? (excerptStart + analysis.duration_seconds);
  timelines[key].excerptStart = excerptStart;
  const player = document.createElement('audio');
  player.controls = true;
  player.preload = 'metadata';
  player.src = previousUrls[key];
  player.setAttribute('aria-label', `Play selected excerpt from ${analysis.filename}`);
  card.append(player);
  const keepPlaybackInExcerpt = () => {
    if (player.currentTime < excerptStart) player.currentTime = excerptStart;
    else if (player.currentTime > excerptEnd) player.currentTime = excerptEnd;
    if (player.currentTime >= excerptEnd) player.pause();
  };
  player.addEventListener('play', () => {
    if (player.currentTime < excerptStart || player.currentTime >= excerptEnd) player.currentTime = excerptStart;
    requestAnimationFrame(animate);
  });
  player.addEventListener('seeking', keepPlaybackInExcerpt);
  player.addEventListener('timeupdate', () => {
    keepPlaybackInExcerpt();
    refreshTimeline();
  });
  const refreshTimeline = () => {
    if (timelines[key].alignment) drawGrid(key, timelines[key].alignment);
  };
  for (const eventName of ['seeked', 'pause']) player.addEventListener(eventName, refreshTimeline);
  const animate = () => {
    if (!player.paused && !player.ended) {
      refreshTimeline();
      requestAnimationFrame(animate);
    }
  };
  const keyValue = analysis.key_estimate || 'Uncertain';
  const beatValue = analysis.beat_times_seconds.length ? `${analysis.beat_times_seconds.length} detected` : 'Not detected';
  card.insertAdjacentHTML('beforeend', [
    metric('Excerpt duration', `${analysis.duration_seconds} sec`),
    metric('Source range', `${excerptStart.toFixed(2)}–${excerptEnd.toFixed(2)} sec of ${analysis.source_duration_seconds} sec`),
    metric('Beat This tempo', analysis.tempo_bpm ? `${analysis.tempo_bpm} BPM` : 'Uncertain'),
    metric('Librosa global tempo', analysis.librosa_tempo_bpm ? `${analysis.librosa_tempo_bpm} BPM` : 'Uncertain'),
    metric('Estimated key', keyValue),
    metric('Beat positions', beatValue),
    metric('Mean RMS level', `${analysis.rms_dbfs} dBFS`),
  ].join(''));
}

function setupMashupControls(songs) {
  analyses = songs;
  const a = songs.song_a;
  const b = songs.song_b;
  const bpmA = a.tempo_bpm;
  const bpmB = b.tempo_bpm;
  document.querySelector('#mashup-name-a').textContent = a.filename;
  document.querySelector('#mashup-name-b').textContent = b.filename;
  document.querySelector('#detected-a').textContent = bpmA
    ? `${bpmA} BPM${a.beat_interval_bpm ? ` · beat spacing ~${a.beat_interval_bpm}` : ''}`
    : 'Not detected';
  document.querySelector('#detected-b').textContent = bpmB
    ? `${bpmB} BPM${b.beat_interval_bpm ? ` · beat spacing ~${b.beat_interval_bpm}` : ''}`
    : 'Not detected';
  document.querySelector('#bpm-a').value = bpmA ?? '';
  document.querySelector('#bpm-b').value = bpmB ?? '';
  document.querySelector('#interpretation-a').value = 'detected';
  document.querySelector('#interpretation-b').value = 'detected';
  for (const [key, song] of [['a', a], ['b', b]]) {
    document.querySelector(`#detected-key-${key}`).textContent = song.key_estimate
      ? `${song.key_estimate}${song.key_confidence == null ? '' : ` · ${Math.round(song.key_confidence * 100)}% confidence`}`
      : 'Uncertain';
    document.querySelector(`#source-key-${key}`).value = song.key_estimate || '';
  }
  const defaultMashupKey = a.key_estimate?.split(' ')[0] || b.key_estimate?.split(' ')[0] || 'C';
  document.querySelector('#target-key').value = defaultMashupKey;
  const available = [bpmA, bpmB].filter((value) => Number.isFinite(value));
  document.querySelector('#target-bpm').value = available.length
    ? (available.reduce((sum, value) => sum + value, 0) / available.length).toFixed(1)
    : '120';
  mashupStatus.textContent = bpmA && bpmB
    ? 'Review the estimates, adjust any BPM values, then set your target tempo and mix.'
    : 'A tempo estimate is missing. Enter that track’s BPM manually to continue.';
  mashupStatus.classList.remove('error');
  document.querySelector('#mashup-output').hidden = true;
  mashupSection.hidden = false;
  schedulePreview();
}

function timelineWindow(key, duration, currentTime) {
  const zoom = Number(document.querySelector(`#zoom-${key}`).value) || 1;
  const windowDuration = duration / zoom;
  const start = Math.max(0, Math.min(duration - windowDuration, currentTime - windowDuration / 2));
  return { start, end: start + windowDuration, duration: windowDuration };
}

function drawGrid(key, song) {
  if (!song) return;
  const alignment = song.alignment;
  const duration = song.analysis.duration_seconds;
  const player = document.querySelector(`#result-${key} audio`);
  const excerptStart = timelines[key].excerptStart || 0;
  const currentTime = Math.max(0, Math.min(duration, (player?.currentTime || excerptStart) - excerptStart));
  const canvas = document.querySelector(`#grid-${key}`);
  const context = canvas.getContext('2d');
  const width = canvas.width;
  const height = canvas.height;
  const visible = timelineWindow(key, duration, currentTime);
  const { start, end } = visible;
  const xFor = (seconds) => ((seconds - start) / visible.duration) * width;
  context.clearRect(0, 0, width, height);
  context.fillStyle = '#111312';
  context.fillRect(0, 0, width, height);
  context.fillStyle = 'rgba(213, 243, 106, 0.10)';
  for (const segment of segments[key]) {
    const segmentStart = segment.start - excerptStart;
    const segmentEnd = segment.end - excerptStart;
    const left = Math.max(0, xFor(segmentStart));
    const right = Math.min(width, xFor(segmentEnd));
    if (right > left) context.fillRect(left, 0, right - left, height);
  }
  const phraseTimes = alignment.phrase_times_seconds;
  const downbeatTimes = alignment.downbeat_times_seconds;
  const manualDownbeat = document.querySelector(`#manual-downbeat-${key}`).value;
  const beats = song.analysis.beat_times_seconds;
  for (const time of beats) {
    if (time < start || time > end) continue;
    const x = xFor(time);
    const isDownbeat = manualDownbeat && Math.abs(time - Number(manualDownbeat)) < 0.02;
    const isPhrase = phraseTimes.some((boundary) => Math.abs(time - boundary) < 0.02);
    const isMeasure = downbeatTimes.some((boundary) => Math.abs(time - boundary) < 0.02);
    context.beginPath();
    context.strokeStyle = isPhrase ? '#d5f36a' : isMeasure ? '#f4a261' : '#697067';
    context.lineWidth = isPhrase || isMeasure ? 3 : 2;
    context.moveTo(x, isPhrase ? 4 : isMeasure ? 14 : 29);
    context.lineTo(x, height - 12);
    context.stroke();
    if (isDownbeat) {
      context.fillStyle = '#f4a261';
      context.beginPath(); context.arc(x, 13, 5, 0, Math.PI * 2); context.fill();
      context.strokeStyle = '#ffffff'; context.lineWidth = 1;
      context.beginPath(); context.arc(x, 13, 7, 0, Math.PI * 2); context.stroke();
    }
    if (timelines[key].selectedBeat != null && Math.abs(time - timelines[key].selectedBeat) < 0.02) {
      context.strokeStyle = '#ffffff';
      context.lineWidth = 2;
      context.beginPath(); context.arc(x, height - 6, 5, 0, Math.PI * 2); context.stroke();
    }
  }
  if (currentTime >= start && currentTime <= end) {
    const x = xFor(currentTime);
    context.strokeStyle = '#ffffff'; context.lineWidth = 2;
    context.beginPath(); context.moveTo(x, 0); context.lineTo(x, height); context.stroke();
  }
}

function renderAlignmentPreview(key, song) {
  const alignment = song.alignment;
  timelines[key].alignment = song;
  drawGrid(key, song);
  const target = Number(document.querySelector('#target-bpm').value) || alignment.selected_bpm;
  const targetPhraseSeconds = (alignment.phrase_beats * 60 / target).toFixed(2);
  const selectedDownbeat = document.querySelector(`#manual-downbeat-${key}`).value;
  const downbeatStart = selectedDownbeat ? `${Number(selectedDownbeat).toFixed(2)} sec (manual)`
    : alignment.downbeat_times_seconds.length ? `${alignment.downbeat_times_seconds[0].toFixed(2)} sec (estimated)` : 'unknown';
  const sourcePhrase = alignment.source_phrase_duration_seconds == null
    ? 'unknown'
    : `${alignment.source_phrase_duration_seconds.toFixed(2)} sec in this recording`;
  const text = `Detected ${alignment.detected_bpm ?? '—'} BPM · using ${alignment.selected_bpm.toFixed(1)} (${alignment.interpretation}). Downbeat ${downbeatStart}; ${alignment.phrase_bars}-bar phrase (${alignment.phrase_beats} beats), ${targetPhraseSeconds} sec at target tempo. Selected start ${alignment.selected_phrase_start_seconds.toFixed(2)} sec; ${alignment.available_full_phrases} complete phrases remain.`;
  document.querySelector(`#grid-summary-${key}`).textContent = text;
}

async function updateAlignmentPreview() {
  if (!files.a || !files.b || !analyses) return;
  previewButton.disabled = true;
  alignmentStatus.classList.remove('error');
  alignmentStatus.textContent = 'Estimating beat phase and phrase boundaries…';
  const body = new FormData(mashupForm);
  body.append('song_a', files.a);
  body.append('song_b', files.b);
  appendSegments(body);
  try {
    const response = await fetch('/api/alignment-preview', { method: 'POST', body });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Could not estimate phrase boundaries.');
    renderAlignmentPreview('a', data.songs.song_a);
    renderAlignmentPreview('b', data.songs.song_b);
    alignmentStatus.textContent = 'Timeline updated. Click a beat marker to seek and set the downbeat. Phrase length changes boundary spacing, not tempo.';
  } catch (error) {
    alignmentStatus.textContent = error.message || 'Could not estimate phrase boundaries.';
    alignmentStatus.classList.add('error');
  } finally {
    previewButton.disabled = false;
  }
}

function schedulePreview() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(updateAlignmentPreview, 350);
}

for (const key of ['a', 'b']) {
  const interpretation = document.querySelector(`#interpretation-${key}`);
  const bpmInput = document.querySelector(`#bpm-${key}`);
  interpretation.addEventListener('change', () => {
    const detected = analyses?.[`song_${key}`]?.tempo_bpm;
    const factor = { detected: 1, half: 0.5, double: 2, custom: null }[interpretation.value];
    if (factor && detected) bpmInput.value = (detected * factor).toFixed(1);
    schedulePreview();
  });
  bpmInput.addEventListener('input', () => {
    if (interpretation.value !== 'custom') interpretation.value = 'custom';
    schedulePreview();
  });
  document.querySelector(`#phrase-length-${key}`).addEventListener('change', schedulePreview);
  document.querySelector(`#zoom-${key}`).addEventListener('input', () => {
    document.querySelector(`#zoom-value-${key}`).value = `${document.querySelector(`#zoom-${key}`).value}×`;
    if (timelines[key].alignment) drawGrid(key, timelines[key].alignment);
  });
  document.querySelector(`#grid-${key}`).addEventListener('click', (event) => {
    const song = timelines[key].alignment;
    if (!song) return;
    const canvas = event.currentTarget;
    const bounds = canvas.getBoundingClientRect();
    const px = (event.clientX - bounds.left) * canvas.width / bounds.width;
    const player = document.querySelector(`#result-${key} audio`);
    const duration = song.analysis.duration_seconds;
    const visible = timelineWindow(key, duration, player?.currentTime || 0);
    const clickedTime = visible.start + (px / canvas.width) * visible.duration;
    const visibleBeats = song.analysis.beat_times_seconds.filter((beat) => beat >= visible.start && beat <= visible.end);
    const beats = visibleBeats.length ? visibleBeats : song.analysis.beat_times_seconds;
    const nearest = beats.reduce((best, beat) =>
      Math.abs(beat - clickedTime) < Math.abs(best - clickedTime) ? beat : best,
    beats[0] ?? clickedTime);
    if (song.analysis.beat_times_seconds.length) {
      timelines[key].selectedBeat = nearest;
      document.querySelector(`#manual-downbeat-${key}`).value = String(nearest);
      if (player) player.currentTime = timelines[key].excerptStart + nearest;
      schedulePreview();
    } else if (player) {
      player.currentTime = timelines[key].excerptStart + Math.max(0, Math.min(duration, clickedTime));
    }
    drawGrid(key, song);
  });
  document.querySelector(`#clear-downbeat-${key}`).addEventListener('click', () => {
    document.querySelector(`#manual-downbeat-${key}`).value = '';
    timelines[key].selectedBeat = null;
    schedulePreview();
  });
}
document.querySelector('#target-bpm').addEventListener('input', () => {
  schedulePreview();
});
previewButton.addEventListener('click', updateAlignmentPreview);

for (const key of ['a', 'b']) {
  const slider = document.querySelector(`#volume-${key}`);
  slider.addEventListener('input', () => {
    document.querySelector(`#volume-${key}-value`).value = `${Math.round(Number(slider.value) * 100)}%`;
  });
}

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  if (!files.a || !files.b) return;
  if (segments.a.length !== 1 || segments.b.length !== 1) {
    updateSegmentStatus();
    return;
  }
  if (files.a.size > 50 * 1024 * 1024 || files.b.size > 50 * 1024 * 1024) {
    statusLine.textContent = 'Each file must be 50 MB or smaller.';
    statusLine.classList.add('error');
    return;
  }
  statusLine.classList.remove('error');
  statusLine.textContent = 'Decoding and analyzing the two selected excerpts…';
  button.disabled = true;
  const body = new FormData();
  body.append('song_a', files.a);
  body.append('song_b', files.b);
  appendSegments(body);
  try {
    const response = await fetch('/api/analyze', { method: 'POST', body });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Analysis failed.');
    renderCard('#result-a', data.songs.song_a, files.a, 'a');
    renderCard('#result-b', data.songs.song_b, files.b, 'b');
    resultSection.hidden = false;
    setupMashupControls(data.songs);
    statusLine.textContent = 'Analysis complete. Play either selected excerpt below.';
  } catch (error) {
    statusLine.textContent = error.message || 'Could not analyze these files.';
    statusLine.classList.add('error');
  } finally {
    updateSegmentStatus();
  }
});

mashupForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  if (!files.a || !files.b) return;
  mashupStatus.classList.remove('error');
  mashupStatus.textContent = 'Stretching, aligning, and mixing the tracks…';
  mashupButton.disabled = true;
  const body = new FormData(mashupForm);
  appendSegments(body);
  body.append('song_a', files.a);
  body.append('song_b', files.b);
  try {
    const response = await fetch('/api/mashup', { method: 'POST', body });
    if (!response.ok) {
      const data = await response.json();
      throw new Error(data.error || 'Mashup generation failed.');
    }
    const audioBlob = await response.blob();
    if (mashupUrl) URL.revokeObjectURL(mashupUrl);
    mashupUrl = URL.createObjectURL(audioBlob);
    document.querySelector('#mashup-player').src = mashupUrl;
    const download = document.querySelector('#download-mashup');
    download.href = mashupUrl;
    document.querySelector('#mashup-meta').textContent =
      `${response.headers.get('X-Mashup-Duration')} sec · ${response.headers.get('X-Mashup-Target-Bpm')} BPM`;
    const alignment = JSON.parse(response.headers.get('X-Mashup-Alignment') || '{}');
    const drift = (name, values) => `${name} within-bar residual ${values.start}/${values.middle}/${values.end} ms (first/middle/last, max ${values.max_abs_ms} ms)`;
    const shift = (semitones) => semitones === 0 ? 'no pitch shift' : `${semitones > 0 ? '+' : ''}${semitones} semitones`;
    document.querySelector('#mashup-alignment-report').textContent =
      `The mashup uses only the two selected excerpts. ${alignment.phrase_count} aligned phrase chunks across ${alignment.bar_count} bars. Key center ${alignment.target_key} · A ${alignment.source_key_a || 'unknown'} (${shift(alignment.pitch_shift_semitones_a)}); B ${alignment.source_key_b || 'unknown'} (${shift(alignment.pitch_shift_semitones_b)}). Excerpt-relative starts ${alignment.phrase_start_a_seconds.toFixed(2)}s / ${alignment.phrase_start_b_seconds.toFixed(2)}s · A ${alignment.interpretation_a}, downbeat from ${alignment.downbeat_source_a}; B ${alignment.interpretation_b}, downbeat from ${alignment.downbeat_source_b}. ${drift('A', alignment.drift_a_ms)} · ${drift('B', alignment.drift_b_ms)}. Bar boundaries are resynchronized; beat residuals are estimated from the excerpt grids.`;
    document.querySelector('#mashup-output').hidden = false;
    mashupStatus.textContent = 'Excerpt mashup ready. Play it here or download the WAV.';
  } catch (error) {
    mashupStatus.textContent = error.message || 'Could not generate this mashup.';
    mashupStatus.classList.add('error');
  } finally {
    mashupButton.disabled = false;
  }
});
