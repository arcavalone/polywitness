// The phone's side of the wallet page: pair, unlock, ask through the session, lock.
// It runs before overview.js, which finds its way of asking in window.phone.
'use strict';
(() => {
  const byId = id => document.getElementById(id);
  const beat = 10000, limit = 30000;
  const goneLine = 'Your computer could not be reached. If the window closed, start polywitness phone there again.';
  const lost = make('p', 'lostTouch', 'Lost touch with your computer…');
  lost.setAttribute('role', 'status');
  lost.hidden = true;
  document.body.prepend(lost);

  let token = null;  // Kept here and nowhere else.
  let page = null;
  let overview, audit, buildAudit, walletNodes, auditNodes, walletStyle, auditStyle;
  let view = 0;
  let step = 0;  // A screen that was left must not act any more.
  let working = false;
  let made = null;  // The passkey made for one pairing, so a mistyped code does not make another.
  let own = null;  // This phone's id, from the computer's yes until the first unlock.
  let beats = 0, heard = 0, away = null, awayTimer = 0;
  let era = 0;  // Goes up when a session is over. A reply from an older one is ignored.
  let queue = [], flying = 0;
  const tools = pairedTools(make);

  function send(path, data, key) {
    const headers = {'Content-Type': 'application/json', ...(key ? {'X-Polywitness-Session': key} : {})};
    const options = {headers, cache: 'no-store', body: JSON.stringify(data || {}), signal: AbortSignal.timeout(15000)};
    return fetch(path, {method: 'POST', ...options});
  }
  async function refusal(response) {
    let found = null;
    try {
      found = await response.clone().json();
    } catch {
      // A reply from something in between has no reason.
    }
    return {reason: found?.reason, message: typeof found?.error === 'string' ? found.error : goneLine};
  }

  const encode = value => btoa(String.fromCharCode(...new Uint8Array(value)))
    .replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '');
  const decode = value => Uint8Array.from(atob(value.replaceAll('-', '+').replaceAll('_', '/')), c => c.charCodeAt(0));

  // The screens shown in place of the page.
  function make(tag, id, words = '') {
    const n = document.createElement(tag);
    n.id = id;
    n.textContent = words;
    return n;
  }
  const gate = make('section', 'gate');
  const label = make('label', 'gateLabel', 'Code from your computer'), code = make('input', 'gateCode');
  const form = make('form', 'gateForm'), pairButton = make('button', 'gatePair', 'Pair this phone');
  const go = make('button', 'gateGo'), status = make('p', 'gateNote'), title = make('h1', 'gateTitle');
  label.setAttribute('for', 'gateCode');
  for (const [name, value] of Object.entries({type: 'text', inputmode: 'numeric', autocomplete: 'off', maxlength: '16'})) code.setAttribute(name, value);
  title.setAttribute('tabindex', '-1');
  status.setAttribute('role', 'status');
  pairButton.type = 'submit';
  go.type = 'button';
  pairButton.className = go.className = 'main';
  form.append(label, code, pairButton);
  gate.append(document.querySelector('.brand').cloneNode(true), title, make('p', 'gateText'), make('strong', 'gateMatch'), form, go, status);
  document.body.prepend(gate);

  const screens = {
    opening: ['Connecting', 'Looking for your computer.'],
    unreachable: ['Not connected', 'Check that Tailscale is on and that your computer is awake, then try again.', 'Try again', open],
    closed: ['Pairing is not open', 'Start polywitness phone on your computer. When it shows a code, try again here.', 'Try again', open],
    code: ['Pair this phone', 'Type the 10-digit code your computer shows. Your phone will then ask for your face, fingerprint or PIN.'],
    waiting: ['Check your computer', 'Type these 8 characters on your computer to confirm this phone.'],
    finish: ['Almost paired', 'Your computer said yes. Unlock once within 90 seconds, or the pairing is dropped.', 'Unlock to finish', unlock],
    unlock: ['Unlock', 'Use your face, fingerprint or PIN to open the wallet page on your computer.', 'Unlock', unlock],
    locked: ['Locked', 'The figures were cleared from this phone. Unlock to read them again.', 'Unlock', unlock],
    ended: ['Window closed', 'Start polywitness phone on your computer again, then try again here.', 'Try again', open]
  };
  function show(name, note = '', match = '') {
    const [heading, words, action, press] = screens[name];
    ++step;
    title.textContent = heading;
    byId('gateText').textContent = words;
    byId('gateMatch').textContent = match;
    byId('gateMatch').hidden = !match;
    form.hidden = name !== 'code';
    code.value = '';
    go.hidden = !action;
    go.textContent = action || (name === 'opening' ? 'Connecting…' : '');
    if (name === 'opening') go.hidden = false;
    go.onclick = action ? () => once(press) : null;
    status.textContent = note;
    gate.setAttribute('data-screen', name);
    document.body.classList.add('gated');
    title.focus();
    return step;
  }
  async function once(action) {
    if (working) return;
    const previous = step, words = go.textContent;
    go.textContent = 'Connecting…';
    working = true;
    go.disabled = pairButton.disabled = true;
    status.textContent = '';
    try {
      await action();
    } finally {
      working = false;
      if (step === previous) go.textContent = words;
      go.disabled = pairButton.disabled = false;
    }
  }

  // Returns the computer's reply, or null once the right screen says why there is none.
  async function request(path, data, refused) {
    let response;
    try {
      response = await send(path, data);
      if (response.ok) return await response.json();
    } catch {
      show(own ? 'finish' : 'unreachable', goneLine);
      return null;
    }
    const {reason, message} = await refusal(response);
    if (reason === 'ended') end();
    else if (reason === 'closed') own ? unfinished() : show('closed');
    else if (reason === 'busy' || reason === 'bad_request' || reason === 'locked') status.textContent = reason === 'locked' && refused || message;
    else show(own ? 'finish' : 'unreachable', goneLine);
    return null;
  }
  function unfinished() {
    own = made = null;
    show('code', 'Pairing did not finish. Ask for a new code on your computer.');
  }

  async function open() {
    if (!window.PublicKeyCredential) return show('unreachable', 'This browser cannot unlock with your face, fingerprint or PIN here.');
    show('opening');
    const found = await request('/options');
    if (found) return show(found.id ? 'unlock' : 'code');
    // A busy computer keeps the place, which here has no button yet.
    if (gate.getAttribute('data-screen') === 'opening') show('unreachable', status.textContent);
  }

  async function pair() {
    const digits = code.value.replace(/[\s-]/g, '');
    if (!/^\d{10}$/.test(digits)) {
      status.textContent = 'Type all 10 digits of the code.';
      return;
    }
    const found = await request('/options');
    if (!found) return;
    if (found.id) return show('unlock');
    if (made?.challenge !== found.challenge) {
      try {
        const {rawId, response} = await navigator.credentials.create({publicKey: {
          rp: {id: location.hostname, name: 'Polywitness'},
          user: {name: 'phone', displayName: 'Phone', id: crypto.getRandomValues(new Uint8Array(16))},
          challenge: decode(found.challenge), pubKeyCredParams: [{type: 'public-key', alg: -7}],
          authenticatorSelection: {authenticatorAttachment: 'platform', userVerification: 'required'}, attestation: 'none'
        }});
        made = {challenge: found.challenge, fields: {id: encode(rawId), client: encode(response.clientDataJSON),
          auth: encode(response.getAuthenticatorData()), spki: encode(response.getPublicKey())}};
      } catch {
        status.textContent = 'Your phone did not confirm it was you. Try again.';
        return;
      }
    }
    // Before a phone is paired, a locked reply can only mean that the code was wrong.
    const reply = await request('/register', {code: digits, ...made.fields}, 'The computer did not accept that code. Check it and try again.');
    if (!reply) return;
    return poll(show('waiting', 'Waiting for your computer…', reply.match), made.fields.id);
  }
  function poll(mine, id) {
    setTimeout(async () => {
      if (mine !== step) return;
      let response, found;
      try {
        response = await send('/options');
        found = response.ok ? await response.json() : await refusal(response);
      } catch {
        found = {};
      }
      if (mine !== step) return;
      status.textContent = response ? 'Waiting for your computer…' : goneLine;
      if (found.reason === 'ended') return end();
      if (found.reason === 'closed' || (found.id && found.id !== id)) {
        made = null;
        return show('code', 'Your computer did not confirm this phone. Ask for a new code there.');
      }
      if (!found.id) return poll(mine, id);
      own = id;
      show('finish');
    }, 2000);
  }

  async function unlock() {
    const found = await request('/options');
    if (!found) return;
    if (own && found.id !== own) return unfinished();
    if (!found.id) return show('code');
    let given;
    try {
      given = await navigator.credentials.get({publicKey: {
        challenge: decode(found.challenge), rpId: location.hostname, userVerification: 'required',
        allowCredentials: [{type: 'public-key', id: decode(found.id)}]
      }});
    } catch {
      status.textContent = 'Your phone did not unlock. Try again.';
      return;
    }
    const {clientDataJSON, authenticatorData, signature} = given.response;
    const reply = await request('/unlock', {challenge: found.challenge, id: encode(given.rawId), client: encode(clientDataJSON),
      auth: encode(authenticatorData), sig: encode(signature)}, 'The computer did not accept that. Try again.');
    if (!reply) return;
    token = reply.token;
    own = made = null;
    heard = Date.now();
    beats = setInterval(pulse, beat);
    ++step;
    document.body.classList.remove('gated');
    page.restore();
    pump();
  }

  // Leaves no figure behind. The session is over on this side whatever the computer hears of it.
  function drop() {
    const old = token;
    token = null;
    clearInterval(beats);
    lost.hidden = true;
    if (!old) return old;
    ++era;
    flying = 0;
    queue = queue.filter(item => item.lasting);
    tools.wipe();
    page.wipe();
    return old;
  }
  function lock(note = '', tell = true) {
    const old = drop();
    if (!old) return;
    if (tell) send('/close', {}, old).catch(() => {});
    show('locked', note);
  }
  function end() {
    drop();
    own = made = null;
    show('ended');
  }

  async function pulse() {
    const used = token;
    if (!used || document.hidden) return;
    let reason;
    try {
      const response = await send('/heartbeat', {}, used);
      if (response.status === 204) {
        if (used === token) {
          heard = Date.now();
          lost.hidden = true;
        }
        return;
      }
      ({reason} = await refusal(response));
    } catch {
      // Counted below like any other beat that was not heard.
    }
    if (used !== token) return;
    if (reason === 'ended') end();
    else if (reason === 'locked') lock('', false);
    else if (Date.now() - heard >= limit) lock(goneLine);
    else if (Date.now() - heard >= 2 * beat) lost.hidden = false;
  }

  // Suspended pages run no timers, so the clock decides as soon as the page is back.
  document.addEventListener('visibilitychange', () => {
    clearTimeout(awayTimer);
    if (document.hidden) {
      away = Date.now();
      awayTimer = setTimeout(() => lock(), limit);
      return;
    }
    const gone = away === null ? 0 : Date.now() - away;
    away = null;
    if (gone < 0 || gone >= limit) lock();
    else if (Date.now() - heard >= beat) pulse();
  });

  // Two ordinary calls at a time. Stop has a separate allowance while unlocked.
  function pump() {
    while (token && flying < 2 && queue.length) call(queue.shift());
  }
  async function call(item) {
    const used = token, mine = era;
    let response, failure;
    ++flying;
    try {
      response = await send('/call', item.data, used);
      if (item.lasting && response.ok) {
        const mode = await response.clone().json();
        if (mine === era && item.view === view && page === overview) tools.show(mode.paired);
      }
      const {reason} = response.ok ? {} : await refusal(response);
      if (mine === era && reason === 'ended') end();
      if (mine === era && reason === 'locked') lock('', false);
    } catch (error) {
      failure = error;
    }
    if (mine === era) {
      --flying;
      if (item.view !== view) return pump();
      if (failure) item.reject(failure);
      else item.resolve(response);
    } else if (item.lasting && !item.again) {
      // The page still wants to know its mode. It reads a wallet again by itself.
      item.again = true;
      queue.push(item);
    }
    pump();
  }

  function swap(outgoing, incoming, oldStyle, newStyle) {
    ++view;
    queue = [];
    tools.wipe();
    page.wipe();
    for (const n of [...document.body.children]) {
      if (n !== gate && n !== lost && n.tagName !== 'SCRIPT') outgoing.append(n);
    }
    oldStyle.replaceWith(newStyle);
    document.body.append(incoming);
    scrollTo(0, 0);
  }
  function saved(address) {
    if (!token || page !== overview) return;
    if (!auditNodes) {
      walletNodes = document.createDocumentFragment();
      walletStyle = document.head.querySelector('style');
      auditNodes = byId('savedPage').content;
      auditStyle = auditNodes.querySelector('style');
    }
    swap(walletNodes, auditNodes, walletStyle, auditStyle);
    document.title = 'Polywitness · Saved audit';
    if (!audit) buildAudit();
    page = audit;
    page.open(address);
  }
  function back() {
    if (!token || page !== audit) return;
    swap(auditNodes, walletNodes, auditStyle, walletStyle);
    page = overview;
    byId('mode').textContent = document.documentElement.getAttribute('data-theme') === 'light' ? 'Dark mode' : 'Light mode';
    page.restore();
  }
  window.phone = {
    prepare(build) { buildAudit = build; },
    saved, back, lock: () => lock(),
    ask(path, query, headers) {
      // Only the page's own words go out, and the mode takes none.
      const params = path === 'mode' ? {} : Object.fromEntries(query);
      return new Promise((resolve, reject) => {
        const item = {view, data: {path: '/api/' + path, params, wallet: headers['X-Wallet'] || ''}, lasting: path === 'mode', resolve, reject};
        if (path === 'paired/stop' && token) {
          call(item);
          return;
        }
        queue.push(item);
        pump();
      });
    },
    attach(found) {
      if (found.open) {
        audit = found;
        return;
      }
      page = overview = found;
      byId('remember').onchange = null;
      byId('audit').textContent = 'Saved audit';
    }
  };
  byId('remember').disabled = true;
  for (const n of [byId('remember').parentNode, byId('audit'), document.querySelector('header a')]) n.hidden = true;
  const lockButton = make('button', 'lock', 'Lock');
  lockButton.type = 'button';
  lockButton.className = 'edged';
  lockButton.onclick = () => lock();
  byId('mode').before(lockButton);
  form.onsubmit = event => {
    event.preventDefault();
    return once(pair);
  };
  once(open);
})();
