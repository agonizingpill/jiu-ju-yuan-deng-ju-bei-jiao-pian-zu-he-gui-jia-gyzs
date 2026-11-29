import {awaitCompute, request} from '../api.js';
import {el, display} from '../dom.js';
import {status, titleBlock} from '../widgets.js';

export const title = '光台扫描单与补测';
export const key = 'light_sheets';

const BAND_STATE = {
  missing: {label: '缺测', cls: 'missing'},
  active: {label: '实测', cls: 'active'},
  disputed: {label: '争议', cls: 'disputed'},
  accepted: {label: '已裁定', cls: 'accepted'},
};

function badge(state) {
  const meta = BAND_STATE[state] || {label: state, cls: 'missing'};
  return el('span', {class: 'band-badge ' + meta.cls}, meta.label);
}

function bandCell(band) {
  const cell = el('div', {class: 'band-cell'}, badge(band.state));
  if (band.readings.length) {
    cell.append(el('ul', {class: 'readings'}, band.readings.map(reading =>
      el('li', {class: 'reading ' + reading.status},
        el('span', {class: 'reading-value'}, display(reading.value)),
        el('span', {class: 'reading-meta'},
          `${reading.submitter.split('@')[0]} · ${reading.id} · ${reading.status}`)))));
  }
  return cell;
}

function sheetCard(sheet, role, refresh) {
  const estimateView = el('p', {class: 'estimate-line'},
    '缺项估值：', display(sheet.estimates.map(value => value === null ? '留空' : value)));
  const head = el('div', {class: 'record-head'},
    el('h3', {}, sheet.code),
    el('span', {class: 'seal ' + (sheet.sealed ? 'on' : 'off')}, sheet.sealed ? '已封单' : '在测'),
    el('span', {class: 'reel-tag'}, sheet.reel));
  const grid = el('div', {class: 'band-grid'},
    sheet.bands.map(band => el('div', {class: 'band-wrap'},
      el('span', {class: 'band-name'}, `波段 ${band.band}`), bandCell(band))));
  const card = el('article', {class: 'sheet-record' + (sheet.sealed ? ' sealed' : '')},
    head, grid, estimateView);
  if (!sheet.sealed && (role === 'operator' || role === 'reviewer')) {
    card.append(actionsFor(sheet, role, refresh, estimateView));
  }
  return card;
}

function formBox(heading, fields, buttonLabel, onSubmit) {
  const notice = status('');
  const button = el('button', {type: 'submit'}, buttonLabel);
  const form = el('form', {class: 'mini-action'},
    el('h4', {}, heading),
    el('div', {class: 'fields'}, fields),
    button, notice);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    button.disabled = true;
    notice.className = 'status';
    try {
      await onSubmit(form, notice);
      notice.classList.add('ok');
    } catch (error) {
      notice.textContent = error.message;
      notice.classList.add('error');
    } finally {
      button.disabled = false;
    }
  });
  return form;
}

function textField(label, name, value) {
  return el('label', {}, el('span', {}, label),
    el('input', {name, required: '', type: 'text', value: value ?? ''}));
}

function numberField(label, name, value, step = 'any') {
  return el('label', {}, el('span', {}, label),
    el('input', {name, required: '', type: 'number', min: '0', max: '1', step, value: value ?? ''}));
}

function actionsFor(sheet, role, refresh, estimateLine) {
  const wrap = el('div', {class: 'sheet-actions'});

  if (role === 'operator' || role === 'reviewer') {
    wrap.append(formBox('提交补测', [
      textField('波段 1-4', 'band', ''),
      numberField('透过率 0-1', 'value', ''),
    ], '补测入账', async (form, notice) => {
      const data = new FormData(form);
      const payload = {sheet: sheet.code, band: Number(data.get('band')), value: Number(data.get('value'))};
      const out = await request('/light_sheets/add-reading', payload);
      notice.textContent = `已入账 · 波段 ${payload.band} 状态 ${BAND_STATE[out.bands[payload.band - 1].state].label}`;
      await refresh();
    }));

    const disputed = sheet.bands.find(band => band.state === 'disputed');
    if (disputed && role === 'reviewer') {
      wrap.append(formBox('复核裁定', [textField('采信读数 ID', 'reading_id', '')],
        '裁定该波段', async (form, notice) => {
          const data = new FormData(form);
          const out = await request('/light_sheets/adjudicate-reading', {
            sheet: sheet.code, reading_id: Number(data.get('reading_id'))});
          notice.textContent = '已裁定，其余读数作废';
          await refresh();
        }));
    }

    wrap.append(formBox('复测全谱估值', [], '估值并回填缺项', async (form, notice) => {
      const queued = await request('/light_sheets/estimate-sheet', {sheet: sheet.code});
      const run = await awaitCompute(queued.token, current => {
        notice.textContent = current.status === 'queued' ? '成分谱拟合排队中…' : current.status;
      });
      if (run.status === 'rejected') throw new Error(run.detail);
      const saved = await request('/light_sheets/save-estimate',
        {sheet: sheet.code, token: queued.token});
      estimateLine.textContent = '缺项估值：' +
        display(saved.estimates.map(value => value === null ? '留空' : value)) +
        `（${run.result.reason}）`;
      notice.textContent = run.result.reason;
      await refresh();
    }));
  }

  if (role === 'reviewer') {
    const seal = formBox('签认封单', [], '封单', async (form, notice) => {
      const out = await request('/light_sheets/seal-sheet', {sheet: sheet.code});
      notice.textContent = out.complete ? '实测四波段齐全，已封单' : '封单被拒绝';
      await refresh();
    });
    wrap.append(seal);
  }
  return wrap;
}

export async function render(root, role) {
  const panel = el('section', {class: 'ledger', 'aria-label': '光台扫描单'});
  const refresh = async () => {
    try {
      const rows = await request('/light_sheets');
      if (!rows.length) {
        panel.replaceChildren(el('h2', {}, '光台扫描单'), status('暂无扫描单，可先在右侧开立。'));
        return;
      }
      panel.replaceChildren(el('h2', {}, '光台扫描单'),
        el('div', {class: 'sheets'}, rows.map(sheet => sheetCard(sheet, role, refresh))));
    } catch (error) {
      panel.replaceChildren(status(error.message, 'error'));
    }
  };

  const opener = el('section', {class: 'actions'},
    formBox('开立扫描单（先存实测波段）', [
      textField('扫描单号', 'code', 'LT-RUBY'),
      textField('色片卷', 'reel', 'REEL-H'),
      textField('实测 {波段:读数}', 'readings', '{"1": 0.81, "2": 0.5}'),
    ], '开立', async (form, notice) => {
      const data = new FormData(form);
      const payload = {
        code: String(data.get('code')), reel: String(data.get('reel')),
        readings: JSON.parse(data.get('readings')),
      };
      await request('/light_sheets/open-sheet', payload);
      notice.textContent = '已开立，缺测波段留空';
      form.reset();
      await refresh();
    }));

  root.replaceChildren(
    titleBlock('光台扫描单', title,
      '凑不齐四个波段时先把实测读数存入扫描单；用复测全谱拟合成分谱估算缺项，分不清两种成分则留空。' +
      '两人补测不同波段各自入账，同波段读数不合由复核员裁定。补测入账即作废旧估值；' +
      '仅当实测齐全且无争议时方可签认封单，估值不参与送算或参考。'),
    el('div', {class: 'work split'}, panel,
      (role === 'operator' || role === 'reviewer') ? opener : null));
  await refresh();
}
