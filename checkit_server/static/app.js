'use strict';

const $ = id => document.getElementById(id);
const smallScreen = matchMedia('(max-width: 820px)');
const labels = {
  title: ['论文数据核查', 'Manuscript data review'],
  intro: ['对照原始记录、图表和论文结论，找出需要复算或补充说明的地方。', 'Compare source data, figures and claims to find what needs recalculation or clarification.'],
  welcome: ['进入团队工作区', 'Team workspace'],
  access: ['请使用管理员提供的访问码。', 'Use the access code from your administrator.'],
  code: ['访问码', 'Access code'],
  login: ['进入 CheckIt', 'Open CheckIt'],
  logout: ['退出', 'Sign out'],
  dismiss: ['关闭', 'Dismiss'],
  newChat: ['新建核查', 'New review'],
  recent: ['核查记录', 'History'],
  empty: ['暂无记录', 'No reviews yet'],
  materials: ['核查材料', 'Files'],
  example: ['试用合成电极数据', 'Try sample data'],
  exampleQuestion: ['这是合成数据。同一电极可能有多次读数，每支电极权重相等。请复算两组均值，与直接按读数平均的结果对照。哪一组更高？结论会改变吗？', 'These data are synthetic. Some electrodes have repeated readings. Give each electrode equal weight and recalculate the group means. Which group is higher? Does the answer change if each reading gets equal weight?'],
  drop: ['选择文件，或拖放至此', 'Choose files or drop them here'],
  remove: ['移除', 'Remove'],
  overview: ['添加材料并提出问题，或用合成示例试一试。', 'Add files and a question, or try a synthetic example.'],
  question: ['核查问题', 'Review question'],
  placeholder: ['例如，正文中的均值和误差线能否从原始记录复算出来？', 'Can the reported means and error bars be reproduced from these records?'],
  follow: ['继续追问', 'Follow up'],
  more: ['希望进一步核对什么？', 'What would you like to check next?'],
  recheck: ['重新读取全部原件', 'Recheck all original files'],
  to: ['模型与目标', 'Model & host'],
  sending: ['本次发送', 'Sending'],
  first: ['本次问题', 'Question'],
  previous: ['本次问题及上一轮问答', 'Question and previous question–answer pair'],
  retention: ['本站保留', 'Site retention'],
  scope: ['含文件名、读取内容和计算结果（如有）', 'Includes filenames, extracted content and any calculations'],
  sourceOnly: ['.py 文件（含 ZIP 内的文件）仅按文本审阅，不会运行代码。', 'CheckIt reviews .py files, including those in ZIP archives, as text only. It never runs the code.'],
  hiddenSheets: ['可能包含隐藏工作表', 'May include hidden sheets'],
  previews: ['可发送图片预览。', 'May include image previews.'],
  notice: ['本站删除记录无法撤回已发送给模型的内容。', 'Deleting a review here cannot recall content sent to the model.'],
  consent: ['我有权分享这些材料，并同意本次发送。', 'I have permission to share these materials and authorize this request.'],
  submit: ['开始核查', 'Start review'],
  send: ['发送追问', 'Send follow-up'],
  human: ['模型可能出错，请对照原始材料核实结果。', 'Models can make mistakes. Verify the results against your source files.'],
  queued: ['正在排队', 'Queued'],
  running: ['正在核查', 'Running'],
  done: ['已完成', 'Completed'],
  failed: ['未完成', 'Failed'],
  waiting: ['状态将自动更新，可稍后从核查记录中查看。', 'Status updates automatically. You can also return via History.'],
  checking: ['。完整回复通过检查后即可查看。', '. The full response will appear once it passes validation.'],
  conversation: ['核查详情', 'Review details'],
  expires: ['到期时间', 'Expires'],
  download: ['下载 Markdown', 'Download Markdown'],
  deleteChat: ['删除对话', 'Delete thread'],
  deleteTitle: ['删除整段对话？', 'Delete this thread?'],
  deleteWarning: ['本站将删除这段对话的全部问答和原件，无法撤销。', 'All turns and original files in this thread will be deleted from this site. This cannot be undone.'],
  cancel: ['取消', 'Cancel'],
  confirmDelete: ['确认删除', 'Delete permanently'],
  discard: ['放弃尚未发送的内容？', 'Discard the unsent draft?'],
  noVision: ['仅处理文本', 'Text only'],
  unauthorized: ['访问码无效或会话已到期，请重新登录。', 'Check your access code or sign in again.'],
  forbidden: ['此次请求未获许可。', 'This request is not permitted.'],
  busy: ['任务正在进行或队列已满，请稍后再试。', 'A job is active or the queue is full. Try again later.'],
  too_large: ['材料超过大小限制，请减少文件或缩小体积。', 'The upload exceeds the size limit. Use fewer or smaller files.'],
  invalid_files: ['请核对文件数量、名称、大小和格式。', 'Check the file count, names, sizes and formats.'],
  invalid_request: ['请检查问题和材料并重新确认发送。', 'Check your question and files, then confirm again.'],
  not_found: ['记录可能已经到期或删除，请刷新页面。', 'This review may have expired or been deleted. Refresh the page.'],
  limit: ['已达到使用上限，请稍后再试或联系管理员。', 'Usage limit reached. Try later or contact your administrator.'],
  unsupported: ['无法读取材料，请换用支持的文件格式。', 'Cannot read this material. Use a supported format.'],
  upstream_timeout: ['上游模型服务返回超时错误。CheckIt 不会自动再次提交。', 'The model service reported a timeout. CheckIt will not resubmit automatically.'],
  timeout: ['CheckIt 等待模型回复超时，不会自动再次提交。', 'CheckIt timed out waiting for the model response and will not resubmit automatically.'],
  provider_auth: ['模型认证失败，请联系管理员。', 'Model authentication failed. Contact your administrator.'],
  provider_busy: ['模型服务繁忙，请稍后再试。', 'The model is busy. Try again later.'],
  provider_invalid: ['模型返回内容异常，请联系管理员。', 'Invalid model response. Contact your administrator.'],
  provider_unavailable: ['暂时无法连接模型。', 'The model is temporarily unavailable.'],
  refused: ['模型拒绝了这次请求。', 'The model declined this request.'],
  incomplete: ['模型回复中断或不完整。CheckIt 不会自动再次提交。', 'The model response was interrupted or incomplete. CheckIt will not resubmit automatically.'],
  interrupted: ['核查中断，未能完成。', 'This review was interrupted.'],
  context_limit: ['已达到对话上限，请新建核查。', 'Conversation limit reached. Start a new review.'],
  config_changed: ['服务配置已更改，请刷新页面，重新核对发送目标和材料。', 'Settings changed. Refresh the page and verify the destination and materials again.'],
  configuration_changed: ['排队期间模型配置已更改，请刷新后重新核对。', 'Model settings changed while queued. Refresh and check the settings again.'],
  network: ['无法确认请求结果，请检查连接并刷新页面。', 'Could not verify this request. Check your connection and refresh.'],
};

let lang = 'zh';
let config;
let files = [];
let jobs = [];
let chain = [];
let locked = false;
let stale = false;
let errorCode;
let poll;
let revision = 0;

const t = key => (Object.hasOwn(labels, key) ? labels[key] : labels.network)[lang === 'zh' ? 0 : 1];
const active = job => job.status === 'queued' || job.status === 'running';
const hasAnswer = job => job.status === 'done' && !job.error && typeof job.answer === 'string' && !!job.answer.trim();
const current = () => chain.at(-1);
const itemPath = id => 'jobs/' + encodeURIComponent(id);
const formatTime = seconds => new Date(seconds * 1000).toLocaleString(
  lang === 'zh' ? 'zh-CN' : 'en-GB',
  {month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit'}
);

function element(tag, text, className) {
  const el = document.createElement(tag);
  if (text != null) el.textContent = text;
  if (className) el.className = className;
  return el;
}

function error(code) {
  errorCode = code;
  $('errorBox').hidden = !code;
  $('error').textContent = code ? t(code) : '';
}

async function api(path, method = 'GET', body) {
  const headers = {};
  if (method !== 'GET') headers['X-CheckIt'] = '1';
  if (body && !(body instanceof FormData)) {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(body);
  }
  const response = await fetch('./api/' + path, {
    method, headers, body, credentials: 'same-origin', mode: 'same-origin',
    redirect: 'error', cache: 'no-store',
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.detail);
  return data;
}

function failure(reason) {
  if (reason.message === 'unauthorized' && config?.authenticated) signedOut();
  if (reason.message === 'config_changed') stale = true;
  error(reason.message || 'network');
}

function signedOut() {
  revision++;
  clearTimeout(poll);
  config.authenticated = false;
  jobs = [];
  reset();
  $('loginForm').reset();
  $('workspace').hidden = $('logout').hidden = true;
  $('gate').hidden = false;
  $('code').focus();
}

async function action(fn) {
  if (locked) return;
  locked = true;
  revision++;
  clearTimeout(poll);
  error(stale && config?.authenticated ? 'config_changed' : undefined);
  $('consent').checked = false;
  updateControls();
  try {
    await fn();
  } catch (reason) {
    failure(reason);
  } finally {
    locked = false;
    updateControls();
    schedule();
  }
}

function updateControls() {
  for (const id of ['code', 'login', 'logout', 'language', 'newChat']) $(id).disabled = locked;
  $('composer').disabled = locked || stale;
  $('deleteChat').disabled = locked || jobs.some(job => job.root === current()?.root && active(job));
  $('submit').disabled = !$('consent').checked || !$('question').value.trim() || (!current() && !files.length);
}

function reset(next = []) {
  chain = next;
  files = [];
  $('reviewForm').reset();
  $('consent').checked = $('recheck').checked = false;
  if (smallScreen.matches) $('recents').open = false;
  render();
}

function render() {
  document.documentElement.lang = lang === 'zh' ? 'zh-CN' : 'en';
  document.querySelectorAll('[data-t]').forEach(el => { el.textContent = t(el.dataset.t); });
  $('language').querySelector('span').textContent = lang === 'zh' ? 'English' : '中文';
  if (!config) return;
  $('site').textContent = config.site;
  $('site').hidden = !config.site || config.site.trim().toLowerCase() === 'checkit';
  const types = config.extensions.join(', ');
  $('files').accept = types;
  $('limits').textContent = (lang === 'zh'
    ? '最多 ' + config.max_files + ' 份，共 ' + config.max_mb + ' MiB'
    : 'Up to ' + config.max_files + ' files, ' + config.max_mb + ' MiB total') + ' · ' + types;
  $('destination').textContent = [config.model, config.destination, !config.vision && t('noVision')].filter(Boolean).join(' · ');
  const last = current();
  $('retention').textContent = last ? t('expires') + ' · ' + formatTime(chain[0].expires)
    : config.retention_hours + (lang === 'zh' ? ' 小时' : ' hours');
  $('heading').textContent = t(last ? 'conversation' : 'newChat');
  $('summary').textContent = last ? t('expires') + ' · ' + formatTime(chain[0].expires) : t('overview');
  $('deleteChat').hidden = !last;
  $('upload').hidden = !!last;
  $('recheckLine').hidden = !last || !chain[0].files.length;
  $('reviewForm').hidden = !!last && last.status !== 'done';
  $('questionLabel').textContent = t(last ? 'follow' : 'question');
  $('question').placeholder = t(last ? 'more' : 'placeholder');
  $('submit').querySelector('span').textContent = t(last ? 'send' : 'submit');
  renderHistory();
  renderThread();
  renderFiles();
}

function renderFiles() {
  $('fileList').replaceChildren();
  files.forEach((file, index) => {
    const item = element('li');
    const remove = element('button', '×', 'danger');
    remove.type = 'button';
    remove.setAttribute('aria-label', t('remove') + ' ' + file.name);
    remove.onclick = () => {
      files.splice(index, 1);
      renderFiles();
    };
    item.append(element('bdi', file.name), element('small', Math.ceil(file.size / 1024) + ' KiB'), remove);
    $('fileList').append(item);
  });
  disclose();
}

function disclose() {
  $('consent').checked = false;
  let names = files.map(file => file.name);
  if (current()) names = $('recheck').checked ? chain[0].files : [];
  const scope = [t(current() ? 'previous' : 'first'), ...names];
  if (names.length) {
    scope.push(t('scope'));
    if (names.some(name => /\.(py|zip)$/i.test(name))) scope.push(t('sourceOnly'));
    if (names.some(name => /\.(xlsx|zip)$/i.test(name))) scope.push(t('hiddenSheets'));
    if (config.vision && names.some(name => /\.(jpe?g|png|docx|zip)$/i.test(name))) scope.push(t('previews'));
  }
  $('sending').textContent = scope.join(' · ');
  updateControls();
}

function addFiles(incoming) {
  error();
  $('consent').checked = false;
  updateControls();
  const next = files.concat(Array.from(incoming));
  const names = new Set(next.map(file => file.name.toLowerCase()));
  if (names.size !== next.length || next.length > config.max_files ||
      next.some(file => !file.size || !config.extensions.some(ext => file.name.toLowerCase().endsWith(ext)))) {
    return error('invalid_files');
  }
  if (next.reduce((sum, file) => sum + file.size, 0) > config.max_mb * 1024 * 1024) return error('too_large');
  files = next;
  renderFiles();
}

function canLeave() {
  return (!files.length && !$('question').value.trim()) || confirm(t('discard'));
}

$('example').onclick = () => {
  if (!canLeave()) return;
  files = [];
  const csv = 'group,electrode,reading\nA,A1,2.1\nA,A2,3.9\nA,A3,11.8\nA,A3,12.0\nA,A3,12.2\nB,B1,6\nB,B2,7\nB,B3,8\n';
  addFiles([new File([csv], 'synthetic-electrodes.csv', {type: 'text/csv'})]);
  $('question').value = t('exampleQuestion');
  updateControls();
};
for (const type of ['dragover', 'drop']) {
  window.addEventListener(type, event => {
    if (event.dataTransfer.types.includes('Files')) event.preventDefault();
  });
}
$('drop').onclick = () => $('files').click();
$('files').onchange = () => {
  addFiles($('files').files);
  $('files').value = '';
};
$('drop').ondragover = event => {
  event.preventDefault();
  $('drop').classList.add('over');
};
$('drop').ondragleave = () => $('drop').classList.remove('over');
$('drop').ondrop = event => {
  event.preventDefault();
  $('drop').classList.remove('over');
  if (!$('composer').disabled && !current()) addFiles(event.dataTransfer.files);
};
$('question').oninput = $('recheck').onchange = disclose;
$('consent').onchange = updateControls;

// Render a small Markdown subset. HTML, remote images and links stay inert.
function richText(parent, text) {
  for (const part of text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g)) {
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
      parent.append(element('strong', part.slice(2, -2)));
    } else if (part.startsWith('`') && part.endsWith('`') && part.length > 2) {
      parent.append(element('code', part.slice(1, -1)));
    } else {
      parent.append(part);
    }
  }
}

function answerView(text) {
  const result = element('div', null, 'answer');
  const lines = text.split(/\r?\n/);
  const cells = line => line.trim().replace(/^\||\|$/g, '').split('|').map(s => s.trim());
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (!line.trim()) continue;
    if (line.startsWith('```')) {
      const start = ++i;
      while (i < lines.length && !lines[i].startsWith('```')) i++;
      result.append(element('pre', lines.slice(start, i).join('\n')));
    } else if (line.includes('|') && lines[i + 1]?.includes('|') && cells(lines[i + 1]).every(s => /^:?-{2,}:?$/.test(s))) {
      const box = element('div', null, 'table-scroll');
      const table = element('table');
      const row = (data, tag) => {
        const tr = element('tr');
        for (const value of cells(data)) {
          const cell = element(tag);
          richText(cell, value);
          tr.append(cell);
        }
        table.append(tr);
      };
      row(line, 'th');
      i++;
      while (lines[i + 1]?.includes('|')) row(lines[++i], 'td');
      box.append(table);
      result.append(box);
    } else {
      const block = element(/^#{1,6}\s/.test(line) ? 'h3' : 'p');
      richText(block, line.replace(/^#{1,6}\s+/, '').replace(/^[-*]\s+/, '• '));
      result.append(block);
    }
  }
  return result;
}

function progress(job) {
  const count = job.generated_chars;
  if (job.status !== 'running' || !Number.isSafeInteger(count) || count <= 0) return '';
  if (lang === 'zh') return '已接收 ' + count.toLocaleString('zh-CN') + ' 个字符';
  return count.toLocaleString('en-GB') + (count === 1 ? ' character received' : ' characters received');
}

function waitingText(job) {
  const received = progress(job);
  return received ? received + t('checking') : t('waiting');
}

function download(job) {
  if (!hasAnswer(job)) return;
  const a = element('a');
  const url = URL.createObjectURL(new Blob([job.answer], {type: 'text/markdown;charset=utf-8'}));
  a.href = url;
  a.download = 'CheckIt-' + job.created + '.md';
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

function renderThread() {
  $('thread').replaceChildren();
  for (const job of chain) {
    const turn = element('article', null, 'turn');
    const row = element('div', null, 'row');
    row.append(element('span', t(job.status), 'status'), element('small', formatTime(job.created)));
    turn.append(row, element('p', job.question, 'question'));
    if (!job.parent_id || job.recheck) {
      turn.append(element('small', chain[0].files.join(' · ')));
    }
    for (const warning of job.warnings || []) turn.append(element('p', warning, 'warning'));
    if (active(job)) {
      const note = element('p', waitingText(job), 'note');
      if (job === current()) note.id = 'progress';
      turn.append(note);
    }
    if (job.error) turn.append(element('p', t(job.error), 'warning'));
    if (hasAnswer(job)) {
      const button = element('button', t('download'), 'link');
      if (job === current()) button.id = 'download';
      button.onclick = () => download(job);
      turn.append(answerView(job.answer), button);
    }
    $('thread').append(turn);
  }
}

const historyLabels = new Map();
const historyText = job => progress(job) || t(job.status) + ' · ' + formatTime(job.created);

function renderHistory() {
  const nav = $('history');
  historyLabels.clear();
  nav.replaceChildren();
  if (!jobs.length) nav.append(element('small', t('empty')));
  // Each leaf opens its own chain, including branches created in another tab.
  const parents = new Set(jobs.map(job => job.parent_id));
  const roots = new Map(jobs.filter(job => !job.parent_id).map(job => [job.id, job]));
  for (const job of jobs.filter(job => !parents.has(job.id)).sort((a,b) => b.created - a.created)) {
    const button = element('button');
    const title = (roots.get(job.root) || job).question;
    const label = element('small', historyText(job));
    historyLabels.set(job.id, label);
    button.append(element('span', title), label);
    if (job.id === current()?.id) button.setAttribute('aria-current', 'page');
    button.onclick = () => {
      if (locked || (job.id !== current()?.id && !canLeave())) return;
      action(async () => {
        if (job.id !== current()?.id) reset(await loadChain(job.id));
        if (smallScreen.matches) $('recents').open = false;
        $('heading').focus();
      });
    };
    nav.append(button);
  }
}

async function loadChain(id) {
  const ids = new Set();
  const byId = new Map(jobs.map(job => [job.id, job]));
  while (id && !ids.has(id)) {
    ids.add(id);
    id = byId.get(id)?.parent_id;
  }
  return Promise.all(Array.from(ids).reverse().map(id => api(itemPath(id))));
}

async function refresh() {
  const token = revision;
  const list = await api('jobs');
  if (token !== revision) return;
  // Only status and progress change for an existing job. Preserve focus while polling.
  const previous = jobs;
  jobs = list;
  if (list.length === previous.length && list.every((job, i) => job.id === previous[i].id)) {
    for (const [i, job] of list.entries()) {
      const old = previous[i];
      if (job.status === old.status && job.generated_chars === old.generated_chars) continue;
      const label = historyLabels.get(job.id);
      if (!label) continue;
      const text = historyText(job);
      if (label.textContent !== text) label.textContent = text;
    }
  } else {
    renderHistory();
  }
  updateControls();
  const last = current();
  if (!last) return;
  const record = jobs.find(job => job.id === last.id);
  if (!record) {
    reset();
    error('not_found');
  } else if (record.status !== last.status) {
    const next = await api(itemPath(last.id));
    if (token !== revision) return;
    chain[chain.length - 1] = next;
    render();
  } else if (last.status === 'running' && last.generated_chars !== record.generated_chars) {
    last.generated_chars = record.generated_chars;
    const note = $('progress');
    const text = waitingText(last);
    if (note.textContent !== text) note.textContent = text;
  }
}

function schedule() {
  clearTimeout(poll);
  if (!config?.authenticated || (!jobs.some(active) && !chain.some(active))) return;
  const token = revision;
  poll = setTimeout(async () => {
    try {
      await refresh();
    } catch (reason) {
      if (token === revision) failure(reason);
    }
    if (token === revision) schedule();
  }, 2500);
}

$('reviewForm').onsubmit = event => {
  event.preventDefault();
  if ($('submit').disabled || $('composer').disabled) return;
  const data = new FormData();
  data.set('question', $('question').value.trim());
  data.set('language', lang);
  data.set('consent', '1');
  data.set('config_id', config.config_id);
  if (current()) {
    data.set('parent_id', current().id);
    data.set('recheck', $('recheck').checked ? '1' : '0');
  } else {
    for (const file of files) data.append('files', file);
  }
  action(async () => {
    const job = await api('jobs', 'POST', data);
    jobs.unshift(job);
    reset([...chain, job]);
    $('thread').lastElementChild.scrollIntoView({block: 'nearest'});
  });
};

$('deleteChat').onclick = () => $('removeDialog').showModal();
$('cancelDelete').onclick = () => $('removeDialog').close();
$('confirmDelete').onclick = () => {
  $('removeDialog').close();
  action(async () => {
    await api(itemPath(current().id), 'DELETE');
    jobs = jobs.filter(job => job.root !== current().root);
    reset();
    await refresh();
  });
};
$('newChat').onclick = () => {
  if (!canLeave()) return;
  action(async () => {
    reset();
    $('heading').focus();
  });
};

async function openWorkspace() {
  stale = false;
  $('gate').hidden = true;
  $('workspace').hidden = $('logout').hidden = false;
  $('loginForm').reset();
  reset();
  await refresh();
}

$('loginForm').onsubmit = event => {
  event.preventDefault();
  const code = $('code').value;
  $('code').value = '';
  action(async () => {
    await api('login', 'POST', {code});
    config = await api('config');
    if (!config.authenticated) throw new Error('unauthorized');
    await openWorkspace();
  });
};
$('logout').onclick = () => action(async () => {
  await api('logout', 'POST');
  signedOut();
});
$('dismiss').onclick = () => error();
$('language').onclick = () => {
  const sample = !current() && $('question').value === t('exampleQuestion');
  lang = lang === 'zh' ? 'en' : 'zh';
  if (sample) $('question').value = t('exampleQuestion');
  render();
  error(errorCode);
};
smallScreen.onchange = () => { $('recents').open = !smallScreen.matches; };
action(async () => {
  config = await api('config');
  lang = config.language === 'en' ? 'en' : 'zh';
  $('loading').hidden = true;
  if (config.authenticated) await openWorkspace();
  else signedOut();
});
