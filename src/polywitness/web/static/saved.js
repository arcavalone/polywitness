// Loaded once alongside the shared audit rendering functions.
let selected = '', retryTimer = 0;
const message = el('walletMessage');
document.querySelector('.intro').after(message);
for (const id of ['tapePanel', 'tapeTab', 'walletControls', 'demo', 'export', 'claimTitle',
  'claimHelp', 'claim', 'claimMessage', 'claimResult', 'pageNote', 'emptyWallet', 'collect', 'save']) {
  const item = el(id);
  item.hidden = true;
  item.onclick = item.onsubmit = null;
}
el('tapeTab').disabled = true;
el('search').onsubmit = null;
el('lock').onclick = window.phone.lock;
el('backWallet').onclick = window.phone.back;
const theme = systemDark.onchange;

async function get(path, params = {}) {
  const headers = path === 'wallet' ? {'X-Wallet': selected} : {};
  let response, data;
  try {
    response = await window.phone.ask(path, new URLSearchParams(params), headers);
    data = await response.json();
    if (!data || typeof data !== 'object' || (!response.ok && typeof data.error !== 'string')) throw new Error();
  } catch {
    throw new Error('The computer could not be reached.');
  }
  if (!response.ok) throw Object.assign(new Error(data.error), {reason: data.reason});
  return {...data, status: response.status};
}

function offerRetry(target, reason, action) {
  const button = node('button', 'Try again');
  button.type = 'button';
  button.onclick = () => {
    button.disabled = true;
    action();
  };
  target.replaceChildren();
  if (reason) target.append(node('span', reason));
  target.append(button);
}

function clearBook() {
  for (const id of ['selectedMarket', 'position', 'tapeMessage', 'stamp', 'quote', 'bestBid',
    'spread', 'bestAsk', 'depthSummary', 'bids', 'asks', 'health']) text(id, '');
  for (const id of ['buyCurve', 'sellCurve']) el(id).removeAttribute('d');
}
function clearRange() {
  bounds = null;
  text('range', '');
  for (const name of ['min', 'max', 'value', 'aria-valuetext']) scrub.removeAttribute(name);
}

function wipe() {
  ++inspection;
  text('access', '');
  ++bookRequest;
  ++claimRequest;
  ++ledgerRequest;
  clearTimeout(retryTimer);
  systemDark.onchange = null;
  ledger = markets = claimed = null;
  collectWallet = viewTime = tapeLabel = '';
  for (const id of ['wallet', 'claimed', 'claimTime', 'term', 'time']) el(id).value = '';
  for (const id of ['numbers', 'warning', 'warnings', 'sourceNote', 'lines', 'claimHelp', 'claimMessage',
    'claimResult', 'pageNote', 'chartSummary', 'chartHigh', 'chartMid', 'chartLow', 'share', 'volumeLabel',
    'fees', 'marketNote', 'markets', 'action', 'scopeLabel', 'matches', 'ledger', 'walletState',
    'walletMessage', 'demoMessage', 'assets']) el(id).replaceChildren();
  el('chart').removeAttribute('aria-label');
  for (const id of ['line', 'cashFill']) el(id).removeAttribute('points');
  el('ring').removeAttribute('stroke-dasharray');
  el('makerBar').style.width = '';
  el('audit').hidden = true;
  auditPanels(false);
  clearBook();
  clearRange();
}

function open(address, filter) {
  wipe();
  selected = address;
  systemDark.onchange = theme;
  theme();
  text('access', address ? address.slice(0, 6) + '…' + address.slice(-4) + ' · Read only' : 'Demo · Read only');
  return inspect(beginInspection(false), 0, filter);
}
function reopen(source, offset) {
  const {scope, action, q} = source;
  return open(selected, {scope, action, q, offset});
}
async function inspect(current, polls, filter) {
  if (!polls) text('walletState', 'Reading');
  try {
    const data = await get('wallet');
    if (current !== inspection) return;
    if (data.status === 202) {
      text('walletState', 'Computing');
      if (polls < 20) {
        retryTimer = setTimeout(() => inspect(current, polls + 1, filter), 3000);
      } else {
        offerRetry(message, '', () => open(selected, filter));
      }
      return;
    }
    if (data.saved === false) {
      text('walletState', 'Not saved');
      text('walletMessage', 'No saved audit for this wallet on your computer.');
      return;
    }
    if (data.status !== 200 || !data.audit) throw new Error('The audit could not be read.');
    showWallet(data);
    if (!selected) text('walletState', 'Synthetic');
    if (filter) {
      const {scope, action, q, offset} = filter;
      Object.assign(ledger, {scope, action, q});
      el('term').value = q;
      el('action').value = action;
      showScope();
      choosePanel('activity');
      await loadRows(offset, false);
    }
  } catch (error) {
    if (current !== inspection) return;
    text('walletState', 'Unavailable');
    offerRetry(message, error.message, () => open(selected, filter));
  }
}
async function restore() {
  const current = inspection;
  message.replaceChildren();
  try {
    const mode = await get('mode');
    if (current !== inspection) return;
    if (mode.demo !== !selected) return window.phone.back();
    return open(selected);
  } catch (error) {
    if (current === inspection) offerRetry(message, error.message, restore);
  }
}
window.phone.attach({open, wipe, restore});
