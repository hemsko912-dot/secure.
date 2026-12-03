const $ = id => document.getElementById(id);
const MODEL_URL = 'https://cdn.jsdelivr.net/npm/@vladmandic/face-api@1.7.12/model/';
let token = null, pending = null, stream = null, modelsReady = false, loop = null, busy = false;

/* ---------- API helper (talks to the Node backend) ---------- */
async function api(path, body, method) {
  const r = await fetch(API_BASE + '/api' + path, {
    method: method || (body ? 'POST' : 'GET'),
    headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: 'Bearer ' + token } : {}) },
    body: body ? JSON.stringify(body) : undefined
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(data.error || 'Request failed'), { status: r.status });
  return data;
}
function fail(e) {
  stopCam();
  if (e.status === 401 && token) { token = null; showLogin(); say('Session expired. Sign in again.', 'err'); }
  else if (e.name === 'NotAllowedError') say('Camera blocked. Allow camera access and try again.', 'err');
  else say(e.message, 'err');
}

/* ---------- UI helpers ---------- */
const views = ['register', 'cam', 'login', 'otp', 'done'];
function show(v, title, sub, step) {
  views.forEach(x => $('v-' + x).classList.toggle('hide', x !== v));
  $('title').textContent = title; $('sub').textContent = sub || '';
  [...$('stepper').children].forEach((li, i) => li.className = step == null ? '' : i < step ? 'done' : i === step ? 'active' : '');
  say('');
}
function say(t, cls = '') { const m = $('msg'); m.textContent = t; m.className = 'msg ' + cls; }
function toast(t) { const el = $('toast'); el.textContent = t; el.style.display = 'block'; clearTimeout(toast.t); toast.t = setTimeout(() => el.style.display = 'none', 15000); }
document.querySelectorAll('[data-go]').forEach(b => b.onclick = () => b.dataset.go === 'login' ? showLogin() : showRegister());
const showLogin = () => { token = null; show('login', 'Sign in', 'Step 1 of 4: password', 0); };
const showRegister = () => show('register', 'Create account', 'Set your password and contact, then enroll your face.');

/* ---------- Camera & models ---------- */
async function loadModels() {
  if (modelsReady) return;
  say('Loading face models…');
  await Promise.all([
    faceapi.nets.tinyFaceDetector.loadFromUri(MODEL_URL),
    faceapi.nets.faceLandmark68Net.loadFromUri(MODEL_URL),
    faceapi.nets.faceRecognitionNet.loadFromUri(MODEL_URL)
  ]);
  modelsReady = true;
}
async function startCam() {
  await loadModels();
  stream = await navigator.mediaDevices.getUserMedia({ video: { width: 640, height: 480, facingMode: 'user' } });
  $('video').srcObject = stream;
  await new Promise(r => $('video').onloadedmetadata = r);
  const c = $('overlay'); c.width = $('video').videoWidth; c.height = $('video').videoHeight;
}
function stopCam() { clearInterval(loop); loop = null; busy = false; if (stream) stream.getTracks().forEach(t => t.stop()); stream = null; }
const detect = () => faceapi.detectSingleFace($('video'), new faceapi.TinyFaceDetectorOptions({ inputSize: 320, scoreThreshold: .5 })).withFaceLandmarks().withFaceDescriptor();
function draw(det) {
  const c = $('overlay'), g = c.getContext('2d'); g.clearRect(0, 0, c.width, c.height);
  if (!det) return; const b = det.detection.box;
  g.strokeStyle = '#4cc3ff'; g.lineWidth = 3; g.strokeRect(b.x, b.y, b.width, b.height);
}

/* ---------- Register + enroll face ---------- */
$('btnRegFace').onclick = async () => {
  const u = $('ru').value.trim(), p = $('rp').value, m = $('rm').value.trim();
  if (u.length < 3) return say('Username must be at least 3 characters.', 'err');
  if (p.length < 8) return say('Password must be at least 8 characters.', 'err');
  if (!m) return say('Enter an email or mobile number for OTP.', 'err');
  pending = { username: u, password: p, contact: m };
  show('cam', 'Enroll your face', 'Look at the camera in good light.');
  $('btnCam').textContent = 'Capture face'; $('btnCam').disabled = false; $('btnCam').onclick = enrollFace;
  try { await startCam(); say('Camera ready.'); } catch (e) { fail(e); }
};
async function enrollFace() {
  $('btnCam').disabled = true; say('Scanning…');
  try {
    const det = await detect();
    if (!det) return say('No face found. Face the camera and try again.', 'err');
    await api('/register', { ...pending, face: Array.from(det.descriptor) });
    stopCam(); showLogin(); say('Account created. Sign in to continue.', 'ok');
  } catch (e) { fail(e); } finally { $('btnCam').disabled = false; }
}

/* ---------- Step 1: password ---------- */
$('btnLogin').onclick = async () => {
  try {
    const r = await api('/login/password', { username: $('lu').value.trim(), password: $('lp').value });
    token = r.token; stepFace();
  } catch (e) { say(e.message, 'err'); }
};

/* ---------- Step 2: face recognition (matched on the server) ---------- */
async function stepFace() {
  show('cam', 'Face recognition', 'Step 2 of 4: look at the camera', 1);
  $('btnCam').textContent = 'Scanning…'; $('btnCam').disabled = true;
  try {
    await startCam(); say('Hold still…'); let tries = 0;
    loop = setInterval(async () => {
      if (busy) return; busy = true;
      try {
        const det = await detect(); draw(det); tries++;
        if (det) {
          const r = await api('/login/face', { descriptor: Array.from(det.descriptor) });
          if (r.match) { clearInterval(loop); token = r.token; say('Face matched.', 'ok'); setTimeout(stepLiveness, 600); return; }
        }
        if (tries > 40) { stopCam(); say('Face not recognised. Reload and try again.', 'err'); }
      } catch (e) { fail(e); } finally { busy = false; }
    }, 500);
  } catch (e) { fail(e); }
}

/* ---------- Step 3: liveness (server gives random challenge) ---------- */
const ear = p => { const d = (a, b) => Math.hypot(p[a].x - p[b].x, p[a].y - p[b].y); return (d(1, 5) + d(2, 4)) / (2 * d(0, 3)); };
async function stepLiveness() {
  show('cam', 'Liveness check', 'Step 3 of 4: follow the instructions', 2);
  let ch;
  try { ch = await api('/login/liveness/challenge'); } catch (e) { return fail(e); }
  let phase = 'blink', blinks = 0, closed = false, tries = 0;
  say(`Blink ${ch.blinks} times.`);
  loop = setInterval(async () => {
    if (busy) return; busy = true;
    try {
      const det = await detect(); draw(det); tries++;
      if (tries > 150) { stopCam(); return say('Liveness failed (timeout). Reload and try again.', 'err'); }
      if (!det) return;
      const pts = det.landmarks.positions;
      if (phase === 'blink') {
        const e = (ear(pts.slice(36, 42)) + ear(pts.slice(42, 48))) / 2;
        if (e < .21) closed = true;
        else if (e > .25 && closed) { closed = false; blinks++; say(`Blinks: ${blinks}/${ch.blinks}`); }
        if (blinks >= ch.blinks) { phase = 'turn'; say(`Now turn your head to your ${ch.turn}.`); }
      } else {
        const r = (pts[30].x - pts[0].x) / (pts[16].x - pts[0].x);   // video is mirrored on screen
        if (ch.turn === 'left' ? r > .65 : r < .35) {
          clearInterval(loop);
          const res = await api('/login/liveness', { descriptor: Array.from(det.descriptor) });
          token = res.token; stopCam(); say('Liveness confirmed.', 'ok'); setTimeout(stepOtp, 600);
        }
      }
    } catch (e) { fail(e); } finally { busy = false; }
  }, 150);
}

/* ---------- Step 4: OTP (generated and checked on the server) ---------- */
const boxes = [...Array(6)].map((_, i) => {
  const el = document.createElement('input'); el.maxLength = 1; el.inputMode = 'numeric'; el.setAttribute('aria-label', 'OTP digit ' + (i + 1));
  el.oninput = () => { el.value = el.value.replace(/\D/g, ''); if (el.value && boxes[i + 1]) boxes[i + 1].focus(); };
  el.onkeydown = ev => { if (ev.key === 'Backspace' && !el.value && boxes[i - 1]) boxes[i - 1].focus(); };
  el.onpaste = ev => { const t = (ev.clipboardData.getData('text') || '').replace(/\D/g, '').slice(0, 6); if (t) { ev.preventDefault(); [...t].forEach((c, k) => boxes[k].value = c); } };
  $('otpBoxes').appendChild(el); return el;
});
async function sendOtp() {
  try {
    const r = await api('/login/otp/send', {});
    say('Code sent to ' + r.to + '.', 'ok');
    if (r.devOtp) toast('Demo OTP: ' + r.devOtp);       // only when SHOW_DEV_OTP=true on the server
  } catch (e) { say(e.message, 'err'); }
}
function stepOtp() {
  show('otp', 'One-time code', 'Step 4 of 4: enter the 6-digit code', 3);
  boxes.forEach(b => b.value = ''); boxes[0].focus(); sendOtp();
}
$('btnResend').onclick = sendOtp;
$('btnOtp').onclick = async () => {
  try {
    const r = await api('/login/otp/verify', { code: boxes.map(b => b.value).join('') });
    token = r.token; $('toast').style.display = 'none';
    const me = await api('/me');
    show('done', 'Access granted', `Welcome, ${me.username}. All four checks passed.`, 4);
    [...$('stepper').children].forEach(li => li.className = 'done');
  } catch (e) { say(e.message, 'err'); }
};
$('btnOut').onclick = showLogin;

showLogin();
document.querySelectorAll('[data-eye]').forEach(b => b.onclick = () => { const i = $(b.dataset.eye); i.type = i.type === 'password' ? 'text' : 'password'; });
