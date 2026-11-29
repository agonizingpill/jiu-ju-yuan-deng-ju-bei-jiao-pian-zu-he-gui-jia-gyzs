from sqlalchemy import select

from core.queueing import submit, result
from core.records import get, insert, need, scan, update
from domain.gel_reels_model import gel_reels
from domain.gel_curves_model import gel_curves
from domain.light_sheets_model import light_sheets, light_readings

BAND_COUNT = 4
ACTIVE_STATES = ('active', 'disputed', 'accepted')


def _parse_readings(raw):
    readings = {}
    need(isinstance(raw, dict) and raw, '需提交至少一个波段的实测读数')
    for key, value in raw.items():
        try:
            band = int(key)
        except (TypeError, ValueError):
            band = 0
        need(1 <= band <= BAND_COUNT, '波段编号须在 1 到 4 之间')
        need(type(value) in (int, float) and 0 <= value <= 1,
             f'波段 {band} 需 0 到 1 内的有限透过率')
        readings[band] = float(value)
    return readings


def _invalidate_estimates(conn, sheet):
    # 补测入账即作废旧估值：清空估值并推进版本，乱序回来的旧结果不再显示
    update(conn, light_sheets, sheet['code'],
           estimates=[None] * BAND_COUNT, estimate_version=sheet['estimate_version'] + 1)


def _band_rows(conn, sheet_code, band):
    query = (select(light_readings)
             .where(light_readings.c.sheet == sheet_code, light_readings.c.band == band)
             .order_by(light_readings.c.id))
    return [dict(row) for row in conn.execute(query).mappings()]


def _rows(conn, sheet_code):
    query = (select(light_readings)
             .where(light_readings.c.sheet == sheet_code)
             .order_by(light_readings.c.band, light_readings.c.id))
    return [dict(row) for row in conn.execute(query).mappings()]


def serialize(conn, sheet):
    rows = _rows(conn, sheet['code'])
    bands = []
    for band in range(1, BAND_COUNT + 1):
        entries = [row for row in rows if row['band'] == band]
        states = {row['status'] for row in entries}
        if 'accepted' in states:
            state = 'accepted'
        elif 'disputed' in states:
            state = 'disputed'
        elif 'active' in states:
            state = 'active'
        else:
            state = 'missing'
        bands.append({'band': band, 'state': state, 'readings': entries})
    measured = {str(band): sheet['measured'][band - 1] for band in range(1, BAND_COUNT + 1)}
    output = dict(sheet)
    output['measured'] = measured
    output['bands'] = bands
    output['complete'] = all(item['state'] in ('active', 'accepted') for item in bands)
    return output


def list_sheets(conn, user):
    return [serialize(conn, sheet) for sheet in scan(conn, light_sheets)]


def open_sheet(conn, user, data):
    reel = get(conn, gel_reels, data.reel)
    need(reel['eligible'], '该胶片卷暂不可上光台')
    readings = _parse_readings(data.readings)
    measured = [readings.get(band) for band in range(1, BAND_COUNT + 1)]
    sheet = insert(conn, light_sheets, code=data.code, reel=data.reel, measured=measured,
                   estimates=[None] * BAND_COUNT, estimate_version=0, sealed=False)
    for band, value in readings.items():
        conn.execute(light_readings.insert().values(
            sheet=data.code, band=band, value=value, submitter=user['sub'], status='active'))
    return serialize(conn, get(conn, light_sheets, data.code))


def add_reading(conn, user, data):
    need(1 <= data.band <= BAND_COUNT, '波段编号须在 1 到 4 之间')
    need(type(data.value) in (int, float) and 0 <= data.value <= 1, '需 0 到 1 内的有限透过率')
    sheet = get(conn, light_sheets, data.sheet, lock=True)
    need(not sheet['sealed'], '扫描单已封单，不再接收补测')
    entries = _band_rows(conn, data.sheet, data.band)
    open_entries = [row for row in entries if row['status'] in ('active', 'disputed')]
    need(not any(row['status'] == 'accepted' for row in entries),
                 f'波段 {data.band} 已由复核员裁定，不得再补测')
    need(not any(row['status'] == 'disputed' for row in entries),
                 f'波段 {data.band} 存在待裁定争议，须先由复核员处理')
    if open_entries:
        # 不同波段各自记录；同一波段读数不合即标记争议，等待复核员裁定
        if any(abs(row['value'] - data.value) < 1e-9 for row in open_entries):
            need(False, f'波段 {data.band} 已记录相同读数')
        for row in open_entries:
            conn.execute(light_readings.update().where(light_readings.c.id == row['id'])
                         .values(status='disputed'))
        status = 'disputed'
    else:
        status = 'active'
    conn.execute(light_readings.insert().values(
        sheet=data.sheet, band=data.band, value=float(data.value),
        submitter=user['sub'], status=status))
    measured = list(sheet['measured'])
    measured[data.band - 1] = float(data.value)
    update(conn, light_sheets, data.sheet, measured=measured)
    _invalidate_estimates(conn, sheet)
    return serialize(conn, get(conn, light_sheets, data.sheet))


def adjudicate(conn, user, data):
    sheet = get(conn, light_sheets, data.sheet, lock=True)
    need(not sheet['sealed'], '扫描单已封单')
    chosen = conn.execute(select(light_readings).where(light_readings.c.id == data.reading_id)
                          .with_for_update()).mappings().first()
    need(chosen is not None, '找不到该补测记录')
    chosen = dict(chosen)
    need(chosen['sheet'] == data.sheet, '补测记录不属于该扫描单')
    entries = _band_rows(conn, data.sheet, chosen['band'])
    need(chosen['status'] in ('active', 'disputed'), '该记录已经裁定')
    need(any(row['status'] == 'disputed' for row in entries),
         '该波段读数没有争议，无需裁定')
    for row in entries:
        next_status = 'accepted' if row['id'] == chosen['id'] else 'rejected'
        conn.execute(light_readings.update().where(light_readings.c.id == row['id'])
                     .values(status=next_status))
    measured = list(sheet['measured'])
    measured[chosen['band'] - 1] = chosen['value']
    update(conn, light_sheets, data.sheet, measured=measured)
    _invalidate_estimates(conn, sheet)
    return serialize(conn, get(conn, light_sheets, data.sheet))


def _history_bands(conn):
    return [row['bands'] for row in scan(conn, gel_curves) if row['rechecked']]


def estimate_sheet(conn, user, data):
    sheet = get(conn, light_sheets, data.sheet)
    need(not sheet['sealed'], '扫描单已封单，无需估值')
    # 仅采信无争议读数；争议波段在复核裁定前不参与估值
    observed = {row['band']: row['value'] for row in _rows(conn, data.sheet)
                if row['status'] in ('active', 'accepted')}
    need(observed, '扫描单没有任何无争议的实测波段')
    history = _history_bands(conn)
    need(len(history) >= 12, '复测全谱历史不足 12 条，无法拟合成分谱')
    return submit(user, {'kind': 'light_estimate', 'sheet': data.sheet,
                         'observed': observed, 'history': history,
                         'version': sheet['estimate_version']})


def save_estimate(conn, user, data):
    run = result(user, data.token)
    need(run['input'].get('kind') == 'light_estimate', '计算凭据不是光台估值任务')
    sheet = get(conn, light_sheets, data.sheet, lock=True)
    need(run['input']['sheet'] == data.sheet, '估值结果不属于该扫描单')
    # 版本不一致说明补测已在计算期间入账，乱序回来的旧估值不再显示
    need(run['input']['version'] == sheet['estimate_version'],
         '估值已被新补测作废，请重新估值')
    need(not sheet['sealed'], '扫描单已封单，不再写入估值')
    return update(conn, light_sheets, data.sheet, estimates=run['result']['estimates'])


def seal_sheet(conn, user, data):
    sheet = get(conn, light_sheets, data.sheet, lock=True)
    need(not sheet['sealed'], '扫描单已封单')
    view = serialize(conn, sheet)
    need(view['complete'], '实测波段未齐全或仍有争议，不能签认封单')
    # 估值不随封单入账，封单只确认实测四波段
    update(conn, light_sheets, data.sheet, sealed=True,
           estimates=[None] * BAND_COUNT, estimate_version=sheet['estimate_version'] + 1)
    return serialize(conn, get(conn, light_sheets, data.sheet))
