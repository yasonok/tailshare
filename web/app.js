// TailShare web UI - plain JavaScript, no build step.
const state = { devices: [], current: null };

async function getJSON(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`${url} -> ${res.status}`);
  return res.json();
}

function formatSize(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

async function loadDevices() {
  const data = await getJSON('/api/devices');
  state.devices = data.devices;
  const list = document.getElementById('devices');
  list.innerHTML = '';
  for (const device of state.devices) {
    const item = document.createElement('li');
    item.className = 'device';
    const name = document.createElement('span');
    name.textContent = device.name + (device.is_self ? ' (this device)' : '');
    const stateEl = document.createElement('span');
    stateEl.className = 'state';
    stateEl.textContent = device.kind === 'shared' ? '' : (device.online ? 'online' : 'offline');
    item.append(name, stateEl);
    item.onclick = () => selectDevice(device.id);
    list.appendChild(item);
  }
}

async function selectDevice(deviceId) {
  state.current = deviceId;
  document.querySelectorAll('.device').forEach((el) => el.classList.remove('active'));
  const data = await getJSON(`/api/inbox?device=${encodeURIComponent(deviceId)}`);
  const list = document.getElementById('files');
  list.innerHTML = '';
  for (const file of data.files) {
    const item = document.createElement('li');
    const label = document.createElement('span');
    label.textContent = `${file.name} (${formatSize(file.size)})`;
    const link = document.createElement('a');
    link.href = file.download_url;
    link.textContent = 'download';
    item.append(label, link);
    list.appendChild(item);
  }
  document.getElementById('status').textContent =
    `${data.files.length} file(s) in ${data.folder}`;
}

async function loadEvents() {
  const data = await getJSON('/api/events?limit=15');
  const list = document.getElementById('events');
  list.innerHTML = '';
  for (const event of data.events) {
    const item = document.createElement('li');
    const label = document.createElement('span');
    label.textContent = `${event.filename} -> ${event.target_name}`;
    const when = document.createElement('span');
    when.className = 'state';
    when.textContent = String(event.at || '').slice(0, 19).replace('T', ' ');
    item.append(label, when);
    list.appendChild(item);
  }
}

document.getElementById('upload-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const input = document.getElementById('file-input');
  if (!input.files.length || !state.current) return;
  const body = new FormData();
  body.append('targets', state.current);
  for (const file of input.files) body.append('files', file, file.name);
  const res = await fetch('/api/upload', { method: 'POST', body });
  const data = await res.json();
  document.getElementById('status').textContent = data.ok ? 'sent' : (data.error || 'failed');
  await selectDevice(state.current);
  await loadEvents();
});

(async function init() {
  try {
    await loadDevices();
    await loadEvents();
    document.getElementById('status').textContent = 'ready';
  } catch (err) {
    document.getElementById('status').textContent = String(err);
  }
})();
