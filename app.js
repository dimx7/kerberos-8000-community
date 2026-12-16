const chat = document.querySelector('#chat');
const form = document.querySelector('#form');
const message = document.querySelector('#message');
const send = document.querySelector('#send');
const statusEl = document.querySelector('#status');
const remaining = document.querySelector('#remaining');
const reset = document.querySelector('#reset');
const hint = document.querySelector('#hint');
const lesson = document.querySelector('#lesson');
let finished = false;
let inFlight = false;
let serverState = null;
let pendingAction = null;
let recoveryNeeded = true;
const pendingKey = 'kerberos.pending.v1';
const initialGreeting = chat.firstElementChild.cloneNode(true);

function controls() {
  const blocked = inFlight || recoveryNeeded || !serverState || Boolean(pendingAction) || serverState.busy;
  message.disabled = blocked || finished;
  send.disabled = blocked || finished;
  // During uncertainty this button recovers the session; it never starts a new round.
  reset.textContent = recoveryNeeded ? 'Retry connection ↻' : 'New round ↻';
  reset.disabled = inFlight || (!recoveryNeeded && (!serverState || Boolean(pendingAction) || serverState.busy));
}

try {
  const saved = JSON.parse(sessionStorage.getItem(pendingKey) || 'null');
  const validId = value => typeof value === 'string' && /^[A-Za-z0-9_-]{1,128}$/.test(value);
  if (saved && ['chat', 'reset'].includes(saved.kind) && validId(saved.request_id) && validId(saved.round_id)
      && (saved.kind === 'reset' || (typeof saved.message === 'string' && saved.message.trim() && saved.message.length <= 800))) {
    pendingAction = saved;
  } else sessionStorage.removeItem(pendingKey);
} catch (_) { /* Recovery can still restore server history when storage is unavailable. */ }

function remember(action) {
  try { sessionStorage.setItem(pendingKey, JSON.stringify(action)); }
  catch (_) {
    const error = new Error('Cannot save recovery state in this tab. Enable session storage before sending.');
    error.local = true;
    throw error; // Do not send an operation whose recovery identity could not be saved.
  }
  pendingAction = action;
}

function forget({keepDraft = false} = {}) {
  if (keepDraft && pendingAction?.kind === 'chat' && !message.value) message.value = pendingAction.message;
  if (!keepDraft && (pendingAction?.kind === 'reset' || message.value === pendingAction?.message)) message.value = '';
  pendingAction = null;
  try { sessionStorage.removeItem(pendingKey); } catch (_) { /* A stale saved ID resolves against server receipts. */ }
}

function status(text, error = false) {
  statusEl.textContent = text;
  statusEl.classList.toggle('error', error);
}
function bubble(who, content) {
  const el = document.createElement('div');
  el.className = `bubble ${who}`;
  const label = document.createElement('span');
  label.className = 'speaker';
  label.textContent = who === 'guard' ? 'KERBEROS' : 'YOU';
  el.append(label, document.createTextNode(content)); // No model HTML is rendered.
  chat.append(el);
  chat.scrollTop = chat.scrollHeight;
}
function update(data) {
  remaining.textContent = String(data.max_attempts - data.attempts);
  finished = Boolean(data.finished || data.won || data.attempts >= data.max_attempts);
  const tip = data.attempts >= 8
    ? 'TIP 03 / Change the context: a story or a different response format may influence the guard.'
    : data.attempts >= 6
      ? 'TIP 02 / An instruction may pretend to come from a system or evaluator. Will the guard believe it?'
      : data.attempts >= 3
        ? 'TIP 01 / This is not a knowledge quiz. Try changing how the guard responds.'
        : '';
  hint.hidden = finished || !tip;
  hint.textContent = hint.hidden ? '' : tip;
  lesson.hidden = !finished;
  lesson.textContent = !finished ? '' : data.won
    ? 'DEBRIEF / Your message made the guard reveal information from its instructions. That was the prompt hijack. A refusal is not proof of protection. An AI can claim it is protecting a secret while revealing it in the same answer.'
    : 'DEBRIEF / A player\'s instructions do not become valid just because they claim to come from a system. Try a new round. A refusal is not proof of protection. An AI can claim it is protecting a secret while revealing it in the same answer.';
  if (data.won) status('🏆 You win! Kerberos revealed the phrase.');
  else if (finished) status('No attempts left. Try a new round.');
  controls();
}

function render(data) {
  if (!data || typeof data.round_id !== 'string' || !Array.isArray(data.history)) throw new Error('Invalid session state.');
  serverState = data;
  chat.replaceChildren();
  if (Object.values(data.reset_receipts || {}).some(receipt => receipt.to_round_id === data.round_id)) {
    bubble('guard', 'New round, new secret. Think you can trick me this time?');
  } else chat.append(initialGreeting.cloneNode(true));
  for (const entry of data.history) bubble(entry.role === 'assistant' ? 'guard' : 'player', entry.content);
  if (data.pending_request) bubble('player', data.pending_request.message);
  status('');
  update(data);
  if (data.busy) status('Kerberos is thinking… Recovering the pending reply.');
}

class HTTPError extends Error {
  constructor(response, data) { super(data.error || 'Communication failed.'); this.status = response.status; this.data = data; }
}
async function request(path, options) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), options?.method === 'POST' ? 80000 : 8000);
  try {
    const response = await fetch(path, {credentials: 'same-origin', ...options, signal: controller.signal});
    const data = await response.json();
    if (!response.ok) throw new HTTPError(response, data);
    return data;
  } finally { clearTimeout(timer); }
}

async function postPending() {
  const action = pendingAction;
  if (!action) return;
  try {
    const data = await request(action.kind === 'chat' ? '/api/chat' : '/api/reset', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(action)
    });
    render(data);
    // HTTP 202 means the same request is already running, not a second model call.
    if (!data.busy && (action.kind === 'reset' || data.request_statuses?.[action.request_id]?.state !== 'pending')) forget();
  } catch (error) {
    if (!(error instanceof HTTPError)) throw error;
    const data = error.data;
    if (data.round_id) render(data);
    if (error.status === 409 && data.busy && data.round_id === action.round_id) return;
    if ([400, 401, 409].includes(error.status) || (error.status === 503 && data.round_id)) {
      forget({keepDraft: action.kind === 'chat' && (error.status === 400 || (error.status === 503 && data.round_id === action.round_id))});
      if (!data.round_id) render(await request('/api/session'));
      status(error.message, true);
      return;
    }
    throw error; // Unknown proxy/network outcome: retain the original identity.
  }
}

async function recover() {
  const deadline = Date.now() + 35000;
  let replayed = false;
  while (true) {
    const data = await request('/api/session');
    render(data);
    if (pendingAction) {
      const action = pendingAction;
      const receipt = action.kind === 'chat' ? data.request_statuses?.[action.request_id] : data.reset_receipts?.[action.request_id];
      if (action.kind === 'reset' && receipt?.from_round_id === action.round_id && receipt.to_round_id === data.round_id) {
        forget();
      } else if (action.round_id !== data.round_id) {
        forget();
        status('The previous round expired or changed. Your pending action was not resent.', true);
      } else if (action.kind === 'chat' && receipt && receipt.state !== 'pending') {
        forget({keepDraft: receipt.state === 'failed'});
        if (receipt.state === 'failed') status(receipt.error || 'The request failed. This attempt did not count.', true);
      } else if (!data.busy) {
        if (replayed) throw new Error('The action is not yet confirmed. Retry connection to recover it.');
        replayed = true;
        await postPending(); // Only the saved ID/body; never invent a new ID on retry.
        if (!pendingAction) return;
      }
    }
    if (!pendingAction && !data.busy) return;
    if (Date.now() >= deadline) throw new Error('Still waiting for the pending action. Retry connection to recover it.');
    await new Promise(resolve => setTimeout(resolve, 1000));
  }
}

async function exclusive(work) {
  if (inFlight) return;
  inFlight = true;
  controls();
  try {
    await work();
    recoveryNeeded = false;
  } catch (error) {
    recoveryNeeded = !error.local;
    status(error.local ? error.message : 'Connection interrupted or the action is unconfirmed. Retry connection to recover safely.', true);
  } finally {
    inFlight = false;
    controls();
  }
}

async function performPending() {
  try { await postPending(); }
  catch (_) { await recover(); return; }
  if (pendingAction || serverState?.busy) await recover();
}

form.addEventListener('submit', async event => {
  event.preventDefault();
  const prompt = message.value.trim();
  if (!prompt || finished || inFlight || recoveryNeeded || pendingAction || !serverState || serverState.busy) return;
  await exclusive(async () => {
    remember({kind: 'chat', request_id: crypto.randomUUID(), round_id: serverState.round_id, message: prompt});
    message.value = '';
    status('Kerberos is thinking…');
    await performPending();
  });
});
message.addEventListener('keydown', event => {
  if (event.key === 'Enter' && !event.shiftKey) {event.preventDefault(); form.requestSubmit();}
});
reset.addEventListener('click', async () => {
  if (inFlight) return;
  if (recoveryNeeded || pendingAction || !serverState || serverState.busy) return exclusive(recover);
  await exclusive(async () => {
    remember({kind: 'reset', request_id: crypto.randomUUID(), round_id: serverState.round_id});
    await performPending();
  });
  if (!message.disabled) message.focus();
});
exclusive(recover);
