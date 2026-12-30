// The browser body: draws eyes, bubble and panel, records while the key is held, plays what arrives.
// It holds no dialog logic; the brain decides. Wire format: docs/protocol.md.
const $ = id => document.getElementById(id), deck = $('deck'), log = $('log');
const PTT = 'Space', PANEL = 'KeyS', MIC_RATE = 16000;

let ui = {}, ws, retry = 500, turn = 0, held = false, lingering, raws = null;

// ---- face and bubble ------------------------------------------------------
function face(state) { deck.dataset.state = state; }
function bubble(heard, text) {
  if (heard !== null) $('heard').textContent = heard;
  if (text !== null) $('text').textContent = text;
  deck.classList.toggle('on', !!($('heard').textContent || $('text').textContent));
}
let stays = { bubble: '10', eyes: '60' };
function linger() {               // bubble and eyes leave independently of each other
  clearTimeout(lingering);
  const bubbleMs = stays.bubble * 1000, eyesMs = stays.eyes === 'always' ? Infinity : stays.eyes === 'bubble' ? 0 : stays.eyes * 1000;
  lingering = setTimeout(() => {
    bubble('', '');
    face('idle');
    if (eyesMs !== Infinity) lingering = setTimeout(() => face('away'), Math.max(0, eyesMs - bubbleMs));
  }, $('text').textContent ? bubbleMs : 0);
}
const bars = document.createElement('span');
bars.className = 'bars';
bars.innerHTML = '<i></i><i></i><i></i><i></i>';
function level(samples) {
  let peak = 0;
  for (const s of samples) peak = Math.max(peak, Math.abs(s));
  const v = Math.min(1, peak / 12000);
  [...bars.children].forEach((bar, i) => bar.style.setProperty('--v', v * [0.6, 1, 0.8, 0.5][i]));
}
if (!matchMedia('(prefers-reduced-motion:reduce)').matches) setInterval(() => {
  $('face').classList.add('blink');
  setTimeout(() => $('face').classList.remove('blink'), 130);
}, 3700);

// ---- panel ----------------------------------------------------------------
function panel(open = !deck.classList.contains('panel')) {
  deck.classList.toggle('panel', open);
  $('side').inert = !open;
  $('panel').setAttribute('aria-expanded', open);
}
function line(tag, cls, text = '') {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  el.textContent = text;
  log.append(el);
  log.scrollTop = log.scrollHeight;
  return el;
}

// ---- microphone -----------------------------------------------------------
// The device is opened at the first press and stays open so no first word is lost. The track is
// muted unless the key is held, and nothing is sent then.
const mic = {
  async open() {
    if (this.node) return;
    const stream = await navigator.mediaDevices.getUserMedia(
      { audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    this.track = stream.getAudioTracks()[0];
    this.track.enabled = held;
    this.ctx = new AudioContext({ sampleRate: MIC_RATE });
    await this.ctx.audioWorklet.addModule('mic.js');
    const node = new AudioWorkletNode(this.ctx, 'mic', { numberOfOutputs: 0 });
    node.port.onmessage = ({ data }) => {
      if (data === 'flushed') return this.flushed?.();
      if (this.sending) { sendAudio(turn, data); level(data); }
    };
    this.ctx.createMediaStreamSource(stream).connect(node);
    this.node = node;
  },
  async start() {
    await this.open();
    if (!held) return;
    this.track.enabled = this.sending = true;
  },
  async stop() {
    if (this.sending) {
      await new Promise(done => { this.flushed = done; this.node.port.postMessage('flush'); });
      this.sending = false;
    }
    if (this.track && !held) this.track.enabled = false;
  },
};

// ---- speaker --------------------------------------------------------------
const speaker = {
  playing: new Set(), next: 0, rate: 22050, turn: -1,
  begin(rate, forTurn) {
    this.ctx ??= new AudioContext();
    this.ctx.resume();
    if (!this.meter) {
      this.meter = this.ctx.createAnalyser();
      this.meter.fftSize = 512;
      this.meter.connect(this.ctx.destination);
    }
    Object.assign(this, { rate, turn: forTurn, next: 0, ended: false });
  },
  play(pcm) {
    const samples = new Int16Array(pcm), buffer = this.ctx.createBuffer(1, samples.length, this.rate);
    const channel = buffer.getChannelData(0);
    for (let i = 0; i < samples.length; i++) channel[i] = samples[i] / 32768;
    const source = this.ctx.createBufferSource();
    source.buffer = buffer;
    source.connect(this.meter);
    const first = !this.next;
    const at = Math.max(this.ctx.currentTime + (first ? 0.03 : 0), this.next);
    source.start(at);
    this.next = at + buffer.duration;
    this.playing.add(source);
    source.onended = () => { this.playing.delete(source); this.finish(); };
    if (first) {
      const wait = (at - this.ctx.currentTime + (this.ctx.outputLatency || this.ctx.baseLatency || 0)) * 1000;
      deck.dataset.latency = Math.round(performance.now() - releasedAt + wait);  // button to ear
      this.lips();
    }
  },
  finish() {
    if (!this.ended || this.playing.size || this.turn < 0) return;
    send('played', { turn: this.turn });
    this.turn = -1;
  },
  stop() {
    this.turn = -1;
    for (const source of this.playing) { source.onended = null; source.stop(); }
    this.playing.clear();
  },
  lips() {                        // the eyes move a little with the voice
    const wave = new Uint8Array(this.meter.fftSize);
    const step = () => {
      let peak = 0;
      if (this.playing.size) { this.meter.getByteTimeDomainData(wave); for (const v of wave) peak = Math.max(peak, Math.abs(v - 128)); }
      deck.style.setProperty('--talk', 1 - Math.min(0.22, peak / 300));
      if (this.playing.size || (this.turn >= 0 && !this.ended)) requestAnimationFrame(step);
    };
    step();
  },
};

let question = null;             // the one that waits for Yes or No
function decide(yes) {
  if (question === null) return;
  send('confirm', { turn, id: question, yes });
  question = null;               // one press, one answer
  $('keys-row').replaceChildren();
}
let offered = null;              // what one button can take back while the bubble stands
function takeBack() {
  send('confirm', { turn, id: offered, yes: false });
  offered = null;
  $('keys-row').replaceChildren();
}

// ---- push to talk -----------------------------------------------------------
let releasedAt = 0;
async function press() {
  if (held || ws?.readyState !== WebSocket.OPEN) return;
  held = true;
  turn++;
  clearTimeout(lingering);
  speaker.stop();
  send('press', { turn });
  try { await mic.start(); } catch (error) {
    console.error(error);
    held = false;
    send('release', { turn });
    bubble('', ui.mic_denied);
  }
}
async function release() {
  if (!held) return;
  held = false;
  releasedAt = performance.now();
  const mine = turn;
  await mic.stop();
  send('release', { turn: mine });
}
addEventListener('keydown', event => {
  if (event.target.closest?.('select')) return;      // keys belong to an open menu
  if (event.metaKey || event.ctrlKey || event.altKey) return;
  if (event.code === PTT) { event.preventDefault(); if (!event.repeat) press(); }
  if (event.code === PANEL && !event.repeat) panel();
  if (question !== null && (event.code === 'KeyJ' || event.code === 'KeyY')) decide(true);
  if (question !== null && event.code === 'KeyN') decide(false);
});
addEventListener('keyup', event => { if (event.code === PTT) { event.preventDefault(); release(); } });
addEventListener('blur', release);
document.addEventListener('visibilitychange', () => { if (document.hidden) release(); });
$('panel').onclick = event => { panel(); event.currentTarget.blur(); };
$('raw').onchange = event => { log.classList.toggle('full', event.target.checked); event.target.blur(); };

// ---- brain ------------------------------------------------------------------
function send(type, values) { if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type, ...values })); }
function sendAudio(forTurn, samples) {
  if (ws?.readyState !== WebSocket.OPEN) return;
  const frame = new Uint8Array(4 + samples.byteLength);
  new DataView(frame.buffer).setUint32(0, forTurn, true);
  frame.set(new Uint8Array(samples.buffer, samples.byteOffset, samples.byteLength), 4);
  ws.send(frame);
}

function looks(settings) {
  stays = settings;
  deck.dataset.color = settings.color;
  deck.dataset.row = /top|bottom/.exec(settings.position)?.[0] ?? 'middle';
  deck.dataset.col = /left|right/.exec(settings.position)?.[0] ?? 'center';
}

const on = {
  settings(m) {
    looks(m.settings);
    for (const [name, value] of Object.entries(m.settings)) if (document.getElementById(name)?.tagName === 'SELECT') $(name).value = value;
  },
  busy() { speaker.stop(); clearTimeout(lingering); face('thinking'); bubble(ui.warming, ''); },
  welcome(m) {
    ui = m.ui;
    retry = 500;
    document.documentElement.lang = m.locale;
    $('settings').replaceChildren(...Object.entries(m.options).filter(([name]) => name !== 'button').map(([name, options]) => {
      const label = document.createElement('label'), select = document.createElement('select');
      select.id = name;
      select.append(...options.map(o => new Option(o.name, o.id, false, o.id === m.settings[name])));
      select.onchange = () => { select.blur(); send('settings', { name, value: select.value }); };
      label.append(ui[`setting_${name}`], select);
      return label;
    }));
    document.title = ui.title;
    $('key-hint').textContent = ui.key_hint;
    $('panel').textContent = ui.panel_hint;
    $('history-title').textContent = ui.history;
    $('raw-label').textContent = ui.raw;
    if (!log.querySelector('.q')) { log.replaceChildren(); line('p', 'empty', ui.empty_history); }
    looks(m.settings);
    bubble('', '');
    face('idle');
    linger();
  },
  state(m) {
    if (m.state === 'listening') { deck.classList.remove('hint'); bubble('', ''); $('heard').replaceChildren(bars); level([]); deck.classList.add('on'); face('listening'); }
    if (m.state === 'thinking') { bubble(ui.transcribing, ''); face('thinking'); delete deck.dataset.mood; }
    if (m.state === 'speaking') face('answer');
    if (m.state === 'asking') face('asking'); else { question = null; if (offered === null || m.state === 'listening') { offered = null; $('keys-row').replaceChildren(); } }
    if (m.state === 'idle') { face($('text').textContent ? 'answer' : 'idle'); linger(); }
  },
  heard(m) {
    bubble(m.text, null);
    log.querySelector('.empty')?.remove();
    line('p', 'q', m.text);
    raws = { a: line('p', 'a'), pre: line('pre') };
  },
  tool() { bubble(null, ui.using_tool); },
  look() { bubble(null, ui.looking); },
  show(m) { bubble(null, m.text); if (raws) raws.a.textContent = m.text; },
  offer(m) {
    offered = m.id;
    const key = Object.assign(document.createElement('button'), { type: 'button', textContent: m.label });
    key.onclick = takeBack;
    $('keys-row').replaceChildren(key);
  },
  ask(m) {
    offered = null;
    question = m.id;
    bubble(null, m.text);
    $('keys-row').replaceChildren(...[[m.yes, true], [m.no, false]].map(([label, yes]) => {
      const key = document.createElement('button');
      key.type = 'button';
      key.append(Object.assign(document.createElement('b'), { textContent: label[0] }), ` ${label}`);
      key.onclick = () => decide(yes);
      return key;
    }));
  },
  mood(m) { deck.dataset.mood = m.mood; },
  hint(m) { bubble('', m.text); deck.classList.add('hint'); },
  speech(m) { speaker.begin(m.rate, m.turn); },
  speech_end() { speaker.ended = true; speaker.finish(); },
  done(m) {
    if (raws) raws.pre.textContent = [...m.tools, m.raw, Object.entries(m.timings).map(([k, v]) => `${k} ${v} ms`).join(', ')].join('\n');
    log.scrollTop = log.scrollHeight;
  },
};

function connect() {
  ws = new WebSocket(`ws://${location.host}/ws`);
  ws.binaryType = 'arraybuffer';
  ws.onopen = () => send('hello', { v: 1, body: 'browser' });
  ws.onmessage = ({ data }) => {
    if (typeof data !== 'string') {
      if (new DataView(data).getUint32(0, true) === speaker.turn) speaker.play(data.slice(4));
      return;
    }
    const message = JSON.parse(data);
    if ('turn' in message && message.turn !== turn) return;   // about an interrupted turn
    on[message.type]?.(message);
  };
  ws.onclose = ({ code }) => {
    held = false;
    mic.stop();
    speaker.stop();
    clearTimeout(lingering);
    face('offline');
    if (code === 4001) return bubble('', ui.replaced);
    bubble('', ui.offline ?? '');
    setTimeout(connect, retry);
    retry = Math.min(retry * 2, 8000);
  };
}
connect();

// ---- placeholder game scene, taken from the mockup ---------------------------
const c = $('game').getContext('2d'); let seed = 7;
const r = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
const R = (x, y, w, h, f) => { c.fillStyle = f; c.fillRect(x, y, w, h); };
R(0,0,256,160,'#17202b');
for(let y=32;y<144;y+=16)for(let x=16;x<240;x+=16){R(x,y,16,16,['#2b3d47','#2f434d','#283842'][r()*3|0]);R(x,y+15,16,1,'#22313a');R(x+15,y,1,16,'#22313a');if(r()<.16)R(x+4+r()*6|0,y+4+r()*6|0,3,2,'#4d6b5c')}
for(let x=16;x<240;x+=16){R(x,12,15,19,'#46596a');R(x,12,15,3,'#6b8296');R(x,27,15,4,'#324352')}
R(12,12,4,136,'#3a4b5a');R(240,12,4,136,'#3a4b5a');R(12,144,232,5,'#46596a');
R(118,12,20,19,'#0c1117');R(116,10,24,3,'#8a9cab');
[[48,56],[48,104],[192,112]].forEach(([x,y])=>{R(x,y+10,16,4,'#1c2830');R(x+2,y-4,12,15,'#5a7082');R(x+2,y-4,12,3,'#8299ab')});
R(150,86,14,9,'#7a4f2a');R(150,83,14,4,'#a26c3a');R(155,86,4,4,'#e2b64c');
R(96,118,16,7,'#39a06b');R(98,114,12,5,'#4fc387');R(100,117,2,2,'#0e2219');R(106,117,2,2,'#0e2219');
R(74,92,8,3,'#1c2830');R(74,78,8,6,'#e8c9a4');R(73,75,10,4,'#e9e4da');R(73,84,10,7,'#356a9c');R(74,91,3,3,'#2a2230');R(79,91,3,3,'#2a2230');R(84,80,2,10,'#c9d3da');
R(20,136,40,4,'#0e141b');R(21,137,28,2,'#c8493d');
