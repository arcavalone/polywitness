'use strict';

// The overview owns the host. The session wipes it before leaving that page.
function pairedTools(make) {
  const host = make('div', 'pairedTools');
  document.getElementById('status').parentNode.append(host);
  let generation = 0, timer;
  function wipe() {
    ++generation;
    clearTimeout(timer);
    host.replaceChildren();
    host.hidden = true;
  }
  function button(id, label, action) {
    const item = make('button', id, label);
    item.type = 'button';
    item.className = 'edged';
    item.onclick = action;
    return item;
  }
  async function ask(name, params = {}) {
    const response = await window.phone.ask('paired/' + name, new URLSearchParams(params), {});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error);
    return data;
  }
  function collection(current) {
    const section = make('section', 'pairedCollection');
    const address = make('p', 'pairedAddress');
    address.className = 'mono';
    const note = make('p', 'pairedProgress');
    const action = make('div', 'pairedActions');
    note.setAttribute('role', 'status');
    section.append(make('h2', 'pairedTitle', 'Polymarket collection enabled'), address, note, action);
    host.append(section);
    const titles = {new: 'Start collection', resume: 'Resume collection', retry: 'Retry collection'};
    const states = {
      running: 'Collecting', stopping: 'Stopping after the current request', stopped: 'Stopped',
      complete: 'Complete', paused: 'Paused', incomplete: 'Incomplete', failed: 'Collection failed'
    };
    let request = 0;
    async function update(name = 'status', params) {
      if (current !== generation) return;
      const mine = ++request;
      clearTimeout(timer);
      if (name !== 'status') action.replaceChildren();
      if (name !== 'status') note.textContent = name === 'start' ? 'Starting…' : 'Stopping…';
      try {
        const job = await ask(name, params);
        if (current !== generation || mine !== request) return;
        action.replaceChildren();
        address.textContent = job.address;
        if (job.state === 'idle') {
          if (job.expected === 'checking') {
            note.textContent = 'Checking saved wallet files…';
            timer = setTimeout(() => update(), 5000);
            return;
          }
          if (!job.confirmation) {
            note.textContent = job.expected === 'refresh' ? 'Already collected. Refresh on the computer.' :
              'Check the saved files on the computer before collecting.';
            return;
          }
          note.textContent = 'Your computer will request public wallet records and save them locally. One run, up to 15 minutes. Locking the phone leaves it running.';
          action.append(button('pairedStart', titles[job.expected], () => {
            const {expected, confirmation} = job;
            action.replaceChildren(
              button('pairedConfirm', 'Confirm this wallet', () => update('start', {expected, confirmation})),
              button('pairedCancel', 'Cancel', () => update())
            );
          }));
          return;
        }
        const running = job.state === 'running';
        const label = job.snapshot_kept ? 'Incomplete. Earlier rows kept' :
          job.computer_only ? 'Saved files changed. Finish on the computer' :
          job.limited ? 'Collection limit reached' : states[job.state];
        note.textContent = label + ' · ' + job.rows + (job.rows === 1 ? ' row read · ' : ' rows read · ') +
          job.requests + (job.requests === 1 ? ' request' : ' requests');
        if (running) action.append(button('pairedStop', 'Stop collection', () => update('stop')));
        if (running || job.state === 'stopping') timer = setTimeout(() => update(), 5000);
        else action.append(button('pairedSaved', 'Open saved audit', () => window.phone.saved(job.address)));
      } catch {
        if (current !== generation || mine !== request) return;
        note.textContent = 'Collection status unknown. Check before trying again.';
        action.replaceChildren(button('pairedCheck', 'Check status', () => update()));
        action.append(button('pairedStop', 'Stop collection', () => update('stop')));
      }
    }
    update();
  }
  function replay(current) {
    const section = make('section', 'pairedReplay');
    const panel = make('div', 'pairedPanel');
    const output = make('div', 'pairedBook');
    output.setAttribute('role', 'status');
    const open = button('pairedOpen', 'Open recorded book', load);
    section.append(open, panel, output);
    host.append(section);
    let serial = 0;
    const utc = t => new Date(Number(t)).toISOString().replace('T', ' ').replace('Z', ' UTC');
    async function load() {
      if (current !== generation) return;
      open.disabled = true;
      output.textContent = 'Reading recording…';
      try {
        const data = await ask('recording');
        if (current !== generation) return;
        const market = make('select', 'pairedMarket');
        const label = make('label', 'pairedOutcome', 'Recorded outcome');
        label.setAttribute('for', market.id);
        for (const [asset, title] of Object.entries(data.assets)) {
          const option = make('option', '', title + ' (' + asset + ')');
          option.value = asset;
          market.append(option);
        }
        const slider = make('input', 'pairedTime');
        slider.type = 'range';
        slider.min = data.first;
        slider.max = data.last;
        slider.step = 1;
        slider.value = data.last;
        const when = make('label', 'pairedWhen');
        when.setAttribute('for', slider.id);
        const exact = make('input', 'pairedExact');
        exact.type = 'text';
        exact.setAttribute('inputmode', 'numeric');
        exact.setAttribute('autocomplete', 'off');
        const exactLabel = make('label', 'pairedExactLabel', 'Receive time in Unix milliseconds');
        exactLabel.setAttribute('for', exact.id);
        const title = make('p', 'pairedName');
        function preview() {
          exact.value = slider.value;
          when.textContent = utc(slider.value);
          slider.setAttribute('aria-valuetext', when.textContent);
        }
        async function read() {
          if (current !== generation) return;
          const mine = ++serial;
          preview();
          const asset = market.value, t = slider.value;
          title.textContent = data.assets[asset];
          output.textContent = 'Reading book…';
          try {
            const book = await ask('book', {asset, t});
            if (current !== generation || serial !== mine) return;
            output.replaceChildren(make('p', 'pairedStamp', 'Book at ' + utc(t)));
            if (book.state !== 'ok') {
              output.append(make('p', 'pairedGap', 'No reliable book at this time. Try another time.'));
              return;
            }
            for (const side of ['bids', 'asks']) {
              const rows = book[side] || [];
              const group = make('div', 'paired' + side);
              group.append(make('h3', '', side === 'bids' ? 'Bids · shares' : 'Asks · shares'));
              for (const [price, shares] of rows) {
                const line = make('p', '');
                line.append(make('span', '', price), make('span', '', shares));
                group.append(line);
              }
              if (!rows.length) group.append(make('p', '', 'None'));
              output.append(group);
            }
          } catch (e) {
            if (current !== generation || serial !== mine) return;
            output.replaceChildren(make('p', '', e.message), button('pairedRetry', 'Try again', read));
          }
        }
        slider.oninput = preview;
        slider.onchange = market.onchange = read;
        const latest = button('pairedLatest', 'Latest', () => { slider.value = data.last; read(); });
        const seek = button('pairedSeek', 'Go to time', () => {
          if (!/^[0-9]{1,14}$/.test(exact.value) || Number(exact.value) < data.first ||
              Number(exact.value) > data.last) {
            ++serial;
            output.textContent = 'Enter a whole number from ' + data.first + ' to ' + data.last + '.';
            return;
          }
          slider.value = exact.value;
          read();
        });
        const actions = make('div', 'pairedSeekActions');
        actions.append(seek, latest);
        panel.append(label, market, title, when, slider, exactLabel, exact, actions);
        open.hidden = true;
        read();
      } catch (e) {
        if (current !== generation) return;
        open.disabled = false;
        output.textContent = e.message || 'Recording unavailable. Try again.';
      }
    }
  }
  function show(mode) {
    wipe();
    if (!mode) return;
    host.hidden = false;
    if (mode.collection) collection(generation);
    if (mode.recording) replay(generation);
  }
  wipe();
  return {show, wipe};
}
