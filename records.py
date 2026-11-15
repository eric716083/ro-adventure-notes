# -*- coding: utf-8 -*-
"""RO 冒險筆記的資料規則：帳號、角色、航點、筆記與表格（純函式）。

這個模組只操作解密後的整份資料 ``data``（dict）：不匯入 tkinter、不讀寫檔案，
也不印出或記錄任何內容（資料裡有遊戲密碼）。

連動規則與 v2.4 的單筆操作相同。下面的行號指
``releases/v2.4-portable/ro_notes_v2.4_portable.py``：

* 帳號改名（edit_account，262-264 行）：``account`` 等於舊暱稱的角色改成新暱稱；
  ``airline_account`` 等於舊暱稱時跟著改。航點不動。
* 刪除帳號（delete_account，271-274 行）：角色保留，只把 ``account`` 清成空字串；
  ``airline_account`` 等於被刪帳號時清成空字串。航點不動。
* 角色改名（edit_character，352-354 行）：``pilot`` 等於舊名稱的航點全部改成新名稱。
* 刪除角色（delete_character，359-361 行）：只刪角色本身（照片存在角色紀錄裡，
  所以一併消失）；航點原樣保留，``pilot`` 仍是原本的名稱文字。
* 刪除航點（delete_route，855-858 行）、刪除筆記（delete_note，593-596 行）、
  刪除表格（delete_table，637-640 行）：只刪該筆；分類清單
  （``note_categories``／``table_categories``／``library_categories``）不動。
* 開檔整理（Vault.open，64-69 行）：補預設鍵；筆記與表格的分類「一般」改成「未分類」；
  三份分類清單裡的「一般」改成「未分類」（清單已有「未分類」時直接拿掉「一般」）。

``rename_account``／``rename_character`` 只更新「關聯」，不改帳號或角色紀錄本身；
紀錄本身的欄位（包含名稱）由呼叫端用 ``merge_record`` 寫入，兩者先後順序不拘。
"""
import copy

# 與 v2.4 的 DEFAULT（48 行）相同：一份空白資料應有的鍵。
DEFAULT_DATA = {
    'accounts': [],
    'characters': [],
    'routes': [],
    'notes': [],
    'airline_account': '',
    'tables': [],
}

UNCATEGORIZED = '未分類'
LEGACY_CATEGORY = '一般'
CATEGORY_LIST_KEYS = ('note_categories', 'table_categories', 'library_categories')
LIBRARY_KINDS = ('notes', 'tables')
NOTHING_SELECTED = '沒有選取要刪除的項目。'
NAME_LIMIT = 8
# 角色照片的鍵：v2.9 記圖片檔名（photo_file、photo_thumb_file），v2.8 以前是存在資料檔裡的 base64（photo、photo_thumb）。
PHOTO_FIELDS = ('photo_file', 'photo_thumb_file', 'photo', 'photo_thumb')


# ---------------------------------------------------------------- 內部小工具

def _text(value):
    """把任何值轉成字串：None 變空字串，字串原樣，其他型別用 str()。"""
    if value is None:
        return ''
    if isinstance(value, str):
        return value
    return str(value)


def _list_of(data, key):
    """取出 data[key] 這個清單本身；鍵不存在或不是清單時回傳新的空清單（不修改 data）。"""
    value = data.get(key)
    if isinstance(value, list):
        return value
    return []


def _as_sequence(indexes):
    """把呼叫端給的索引整理成清單：None 變空清單；單一個整數或字串包成一個元素的清單。"""
    if indexes is None:
        return []
    if isinstance(indexes, (int, str)):
        return [indexes]
    return list(indexes)


def _clean_indexes(indexes, length):
    """把索引整理成「不重複、在 0 到 length-1 之間、由大到小」的清單。

    順序不拘、可以重複；超出範圍、負數、布林值與看不懂的值都略過。
    為了方便畫面直接傳清單元件的代號，純數字字串（例如 '3'）也接受。
    由大到小排列是為了讓呼叫端可以依序 del 而不會位移。
    """
    valid = set()
    for value in _as_sequence(indexes):
        if isinstance(value, bool):
            continue
        if isinstance(value, str):
            digits = value.strip()
            if not (digits.isascii() and digits.isdigit()):
                continue
            value = int(digits)
        if not isinstance(value, int):
            continue
        if 0 <= value < length:
            valid.add(value)
    return sorted(valid, reverse=True)


def _field(record, key):
    """取出紀錄的某個欄位；紀錄不是 dict、沒有該欄位或是空值時回傳空字串。"""
    if not isinstance(record, dict):
        return ''
    return record.get(key) or ''


def _name_list(names, limit=NAME_LIMIT):
    """把名稱排成「甲」、「乙」這樣的一行；超過 limit 個時只列前幾個並註明總數。"""
    shown = []
    for name in names[:limit]:
        shown.append('「' + (_text(name).strip() or '未命名') + '」')
    line = '、'.join(shown)
    if len(names) > limit:
        line += ' …等共 ' + str(len(names)) + ' 筆'
    return line


# ---------------------------------------------------------------- 合併更新與重名檢查

def merge_record(old, fields):
    """合併更新（D-05）：就地把 fields 裡的鍵寫進 old，其他鍵原樣保留，回傳 old。

    表單上沒有的欄位（例如角色照片、舊版留下的隱藏欄位）因此不會被洗掉。
    """
    if fields:
        old.update(fields)
    return old


def name_taken(items, name, ignore_index=None, key='name'):
    """檢查 items 裡是否已經有一筆的 key 欄位等於 name。

    比對方式與 v2.4 相同（完全相同才算重複）。ignore_index 是正在編輯的那一筆的位置，
    會被略過，這樣不改名稱直接儲存不會被當成重複。
    """
    for index, item in enumerate(items or ()):
        if index == ignore_index:
            continue
        if isinstance(item, dict) and item.get(key) == name:
            return True
    return False


# ---------------------------------------------------------------- 改名的連動

def rename_account(data, old, new):
    """帳號暱稱從 old 改成 new 時，同步更新所有關聯（規則同 v2.4 edit_account）。

    * ``account`` 等於 old 的角色改成 new。
    * ``airline_account`` 等於 old 時改成 new。
    * 航點不受影響。

    只更新關聯，不改帳號紀錄本身（由呼叫端用 merge_record 寫入）。
    old 是空字串或新舊相同時不做任何事，避免把「未指定帳號」的角色誤連到新帳號。
    回傳 ``{'characters': 改了幾隻角色, 'airline_account': 航空帳號是否跟著改}``。
    """
    summary = {'characters': 0, 'airline_account': False}
    if not old or old == new:
        return summary
    for character in _list_of(data, 'characters'):
        if isinstance(character, dict) and character.get('account') == old:
            character['account'] = new
            summary['characters'] += 1
    if data.get('airline_account') == old:
        data['airline_account'] = new
        summary['airline_account'] = True
    return summary


def rename_character(data, old, new):
    """角色名稱從 old 改成 new 時，同步更新所有關聯（規則同 v2.4 edit_character）。

    ``pilot`` 等於 old 的航點全部改成 new；航點的其他欄位不動。
    只更新關聯，不改角色紀錄本身（由呼叫端用 merge_record 寫入）。
    old 是空字串或新舊相同時不做任何事。回傳 ``{'routes': 改了幾個航點}``。
    """
    summary = {'routes': 0}
    if not old or old == new:
        return summary
    for route in _list_of(data, 'routes'):
        if isinstance(route, dict) and route.get('pilot') == old:
            route['pilot'] = new
            summary['routes'] += 1
    return summary


# ---------------------------------------------------------------- 刪除的連動

def _account_delete_impact(data, targets):
    """計算刪除這些帳號的連帶影響，給刪除與確認文字共用，確保兩邊說的一樣。

    回傳 ``{'names': 被刪的暱稱, 'characters': 會被清除帳號連結的角色數,
    'airline': 目前的航空帳號是否在被刪名單內}``。
    """
    accounts = _list_of(data, 'accounts')
    names = []
    for index in targets:
        name = _field(accounts[index], 'name')
        if name and name not in names:
            names.append(name)
    linked = 0
    for character in _list_of(data, 'characters'):
        if isinstance(character, dict) and character.get('account') in names:
            linked += 1
    return {
        'names': names,
        'characters': linked,
        'airline': data.get('airline_account') in names,
    }


def delete_accounts(data, indexes):
    """批量刪除帳號，連動規則與 v2.4 的單筆 delete_account 相同。

    * 角色資料保留，只把連到被刪帳號的 ``account`` 清成空字串。
    * ``airline_account`` 是被刪帳號時清成空字串。
    * 航點不受影響。

    indexes 順序不拘、可重複；無效的索引略過。
    回傳 ``{'accounts': 刪了幾個, 'characters_unlinked': 幾隻角色被清除帳號連結,
    'airline_cleared': 航空帳號設定是否被清空}``。
    """
    accounts = _list_of(data, 'accounts')
    targets = _clean_indexes(indexes, len(accounts))
    impact = _account_delete_impact(data, targets)
    for character in _list_of(data, 'characters'):
        if isinstance(character, dict) and character.get('account') in impact['names']:
            character['account'] = ''
    if impact['airline']:
        data['airline_account'] = ''
    for index in targets:
        del accounts[index]
    return {
        'accounts': len(targets),
        'characters_unlinked': impact['characters'],
        'airline_cleared': impact['airline'],
    }


def _character_delete_impact(data, targets):
    """計算刪除這些角色的連帶影響，給刪除與確認文字共用。

    回傳 ``{'photos': 其中幾隻有照片, 'routes': 幾個航點會失去角色關聯}``。
    航點只有在「沒有任何留下來的角色與它同名」時才算失去關聯。
    """
    characters = _list_of(data, 'characters')
    doomed = set(targets)
    removed_names = []
    photos = 0
    for index in targets:
        character = characters[index]
        name = _field(character, 'name')
        if name and name not in removed_names:
            removed_names.append(name)
        if any(_field(character, key) for key in PHOTO_FIELDS):
            photos += 1
    remaining_names = []
    for index, character in enumerate(characters):
        if index not in doomed:
            remaining_names.append(_field(character, 'name'))
    orphaned = 0
    for route in _list_of(data, 'routes'):
        pilot = _field(route, 'pilot')
        if pilot in removed_names and pilot not in remaining_names:
            orphaned += 1
    return {'photos': photos, 'routes': orphaned}


def delete_characters(data, indexes):
    """批量刪除角色，連動規則與 v2.4 的單筆 delete_character 相同。

    只刪角色紀錄本身（照片存在角色紀錄裡，所以一併移除）；航點原樣保留、
    ``pilot`` 不改，只是不再對應到任何角色。帳號與航空帳號設定不受影響。
    indexes 順序不拘、可重複；無效的索引略過。
    回傳 ``{'characters': 刪了幾隻, 'routes_orphaned': 幾個航點失去角色關聯}``。
    """
    characters = _list_of(data, 'characters')
    targets = _clean_indexes(indexes, len(characters))
    impact = _character_delete_impact(data, targets)
    for index in targets:
        del characters[index]
    return {'characters': len(targets), 'routes_orphaned': impact['routes']}


def delete_routes(data, indexes):
    """批量刪除航點（同 v2.4 的單筆 delete_route：只刪航點本身，沒有其他連動）。

    indexes 順序不拘、可重複；無效的索引略過。回傳 ``{'routes': 刪了幾個}``。
    """
    routes = _list_of(data, 'routes')
    targets = _clean_indexes(indexes, len(routes))
    for index in targets:
        del routes[index]
    return {'routes': len(targets)}


def _split_library_items(data, items):
    """把 [('notes', 索引), ('tables', 索引), ...] 分成各類的有效索引（由大到小、不重複）。

    類型不是 'notes' 或 'tables'、或項目不是一對值時丟出 ValueError；
    這個檢查在任何刪除之前完成，所以出錯時資料完全沒被動到。
    """
    picked = {kind: [] for kind in LIBRARY_KINDS}
    for item in _as_sequence(items):
        if not isinstance(item, (tuple, list)) or len(item) != 2:
            raise ValueError('項目格式不符，應為（類型, 索引）。')
        kind, index = item
        if kind not in picked:
            raise ValueError('不支援的資料類型：' + _text(kind))
        picked[kind].append(index)
    result = {}
    for kind in LIBRARY_KINDS:
        result[kind] = _clean_indexes(picked[kind], len(_list_of(data, kind)))
    return result


def delete_library_items(data, items):
    """批量刪除筆記與表格；items 是 [('notes', 索引), ('tables', 索引), ...]。

    規則同 v2.4 的 delete_note／delete_table：只刪該筆，分類清單不動。
    順序不拘、可重複；無效的索引略過；類型不明時丟出 ValueError 而且不刪任何東西。
    回傳 ``{'notes': 刪了幾篇, 'tables': 刪了幾張}``。
    """
    targets = _split_library_items(data, items)
    summary = {}
    for kind in LIBRARY_KINDS:
        collection = _list_of(data, kind)
        for index in targets[kind]:
            del collection[index]
        summary[kind] = len(targets[kind])
    return summary


# ---------------------------------------------------------------- 刪除前的確認文字

def _describe_accounts(data, indexes):
    """產生刪除帳號的確認文字：幾個帳號、哪些暱稱、角色與航空帳號受到什麼影響。"""
    accounts = _list_of(data, 'accounts')
    targets = sorted(_clean_indexes(indexes, len(accounts)))
    if not targets:
        return NOTHING_SELECTED
    impact = _account_delete_impact(data, targets)
    lines = [
        '確定刪除 ' + str(len(targets)) + ' 個帳號？',
        _name_list([_field(accounts[index], 'name') for index in targets]),
        '',
    ]
    if impact['characters']:
        lines.append('關聯角色資料不會被刪除，但帳號連結會清除（受影響的角色 '
                     + str(impact['characters']) + ' 隻）。')
    else:
        lines.append('沒有角色連結到選取的帳號。')
    if impact['airline']:
        lines.append('「' + _text(data.get('airline_account')) + '」是目前的航空帳號，'
                     '刪除後航空帳號設定會清空。')
    return '\n'.join(lines)


def _describe_characters(data, indexes):
    """產生刪除角色的確認文字：幾隻角色、哪些名稱、照片與航點受到什麼影響。"""
    characters = _list_of(data, 'characters')
    targets = sorted(_clean_indexes(indexes, len(characters)))
    if not targets:
        return NOTHING_SELECTED
    impact = _character_delete_impact(data, targets)
    lines = [
        '確定刪除 ' + str(len(targets)) + ' 隻角色？',
        _name_list([_field(characters[index], 'name') for index in targets]),
        '',
    ]
    if impact['photos']:
        lines.append('其中 ' + str(impact['photos']) + ' 隻有照片，照片會一併刪除。')
    if impact['routes']:
        lines.append('航空航點紀錄會保留，但有 ' + str(impact['routes'])
                     + ' 個航點會失去角色關聯。')
    else:
        lines.append('沒有航點受到影響。')
    return '\n'.join(lines)


def _describe_routes(data, indexes):
    """產生刪除航點的確認文字：幾個航點，以及各自的「角色 → 目的地」。"""
    routes = _list_of(data, 'routes')
    targets = sorted(_clean_indexes(indexes, len(routes)))
    if not targets:
        return NOTHING_SELECTED
    labels = []
    for index in targets:
        pilot = _text(_field(routes[index], 'pilot')).strip()
        destination = _text(_field(routes[index], 'destination')).strip()
        if pilot and destination:
            labels.append(pilot + ' → ' + destination)
        else:
            labels.append(pilot or destination)
    lines = [
        '確定刪除 ' + str(len(targets)) + ' 個航點？',
        _name_list(labels),
    ]
    return '\n'.join(lines)


def _describe_library(data, items):
    """產生刪除筆記與表格的確認文字：各幾筆、名稱，以及表格會連同幾列資料一起刪除。"""
    targets = _split_library_items(data, items)
    note_indexes = sorted(targets['notes'])
    table_indexes = sorted(targets['tables'])
    if not note_indexes and not table_indexes:
        return NOTHING_SELECTED
    notes = _list_of(data, 'notes')
    tables = _list_of(data, 'tables')
    note_names = [_field(notes[index], 'title') for index in note_indexes]
    table_names = [_field(tables[index], 'name') for index in table_indexes]
    lines = []
    if note_indexes and table_indexes:
        lines.append('確定刪除 ' + str(len(note_indexes) + len(table_indexes)) + ' 筆資料（筆記 '
                     + str(len(note_indexes)) + ' 篇、表格 ' + str(len(table_indexes)) + ' 張）？')
        lines.append('筆記：' + _name_list(note_names))
        lines.append('表格：' + _name_list(table_names))
    elif note_indexes:
        lines.append('確定刪除 ' + str(len(note_indexes)) + ' 篇筆記？')
        lines.append(_name_list(note_names))
    else:
        lines.append('確定刪除 ' + str(len(table_indexes)) + ' 張表格？')
        lines.append(_name_list(table_names))
    if table_indexes:
        row_count = 0
        for index in table_indexes:
            rows = _field(tables[index], 'rows')
            if isinstance(rows, (list, tuple)):
                row_count += len(rows)
        lines.append('')
        lines.append('整張表格與所有資料都會刪除（共 ' + str(row_count) + ' 列）。')
    return '\n'.join(lines)


def describe_delete(data, kind, indexes):
    """回傳刪除確認框要顯示的文字：會刪幾筆、是哪些、連帶影響什麼。不修改 data。

    kind 可以是：

    * ``'accounts'``、``'characters'``、``'routes'``、``'notes'``、``'tables'``：
      indexes 是索引清單（順序不拘、可重複）。
    * ``'library'``：筆記與表格混選，indexes 是 [('notes', 索引), ('tables', 索引), ...]，
      與 delete_library_items 的參數相同。

    文字裡只會出現名稱與數量，不會出現登入帳號或密碼。
    kind 不明時丟出 ValueError；沒有任何有效項目時回傳「沒有選取要刪除的項目。」
    """
    if kind in LIBRARY_KINDS:
        return _describe_library(data, [(kind, index) for index in _as_sequence(indexes)])
    describers = {
        'accounts': _describe_accounts,
        'characters': _describe_characters,
        'routes': _describe_routes,
        'library': _describe_library,
    }
    if kind not in describers:
        raise ValueError('不支援的資料類型：' + _text(kind))
    return describers[kind](data, indexes)


# ---------------------------------------------------------------- 航點

def _split_route_line(line):
    """把一行文字切成（目的地, 備註）。

    有 Tab 時以第一個 Tab 為界（之後的 Tab 換成空白）；沒有 Tab 時以第一個逗號為界
    （半形「,」與全形「，」都算，與本程式其他輸入欄的習慣相同）；都沒有就整行當目的地。
    """
    if '\t' in line:
        destination, memo = line.split('\t', 1)
        memo = memo.replace('\t', ' ')
    else:
        cuts = [position for position in (line.find(','), line.find('，')) if position >= 0]
        if cuts:
            cut = min(cuts)
            destination = line[:cut]
            memo = line[cut + 1:]
        else:
            destination = line
            memo = ''
    return destination.strip(), memo.strip()


def parse_routes_text(text):
    """批量新增航點用：把多行文字轉成 [{'destination': 目的地, 'memo': 備註}, ...]。

    每行一筆，格式是「目的地」、「目的地<Tab>備註」或「目的地,備註」；空行略過。
    目的地是空白的行（例如只有備註）也略過，因為航點一定要有目的地。
    目的地本身含逗號時（例如座標），請用 Tab 分隔的寫法。
    回傳的每一筆只有 destination 與 memo，角色（pilot）由呼叫端補上。
    """
    routes = []
    for line in _text(text).splitlines():
        if not line.strip():
            continue
        destination, memo = _split_route_line(line)
        if not destination:
            continue
        routes.append({'destination': destination, 'memo': memo})
    return routes


def airline_pilots(data):
    """回傳可以當航空角色的角色名稱清單（D-29）。

    有設定航空帳號時，只回傳 ``account`` 等於航空帳號的角色；沒有設定時回傳全部角色。
    ``airline_account`` 指到不存在的帳號時視為沒有設定（與 v2.4 貓貓航空頁的顯示一致）。
    名稱去掉前後空白、去除重複並排序（同 v2.4 route_form 的做法）；沒有名稱的角色略過。
    """
    airline = data.get('airline_account') or ''
    account_names = [_field(account, 'name') for account in _list_of(data, 'accounts')]
    restrict = bool(airline) and airline in account_names
    names = set()
    for character in _list_of(data, 'characters'):
        name = _text(_field(character, 'name')).strip()
        if not name:
            continue
        if restrict and character.get('account') != airline:
            continue
        names.add(name)
    return sorted(names)


# ---------------------------------------------------------------- 開檔與還原共用的資料整理

def _migrate_category_names(names):
    """把分類清單裡的「一般」改成「未分類」；清單本來就有「未分類」時直接拿掉「一般」。

    結果與 v2.4 Vault.open 第 69 行的寫法相同，回傳新的清單。
    """
    has_uncategorized = UNCATEGORIZED in names
    result = []
    for name in names:
        if name != LEGACY_CATEGORY:
            result.append(name)
        elif not has_uncategorized:
            result.append(UNCATEGORIZED)
    return result


def _normalize_table(table):
    """把一張表格整理成固定形狀，有改動回傳 True（不匯入 table_ops 的精簡版 normalize）。

    * 補上缺少的 name、columns、rows。
    * 欄名與儲存格一律是字串：None 變空字串，其他型別用 str()。
    * 每一列補空字串或截短到與欄數相同。
    * 例外：表格沒有任何欄位但列裡有資料時，不截掉資料，改成自動補上
      「欄位1、欄位2…」讓資料留著。
    * columns 或 rows 不是清單（本程式寫不出這種資料）時原樣保留、不處理。
    """
    changed = False
    if 'name' not in table:
        table['name'] = ''
        changed = True
    for key in ('columns', 'rows'):
        value = table.get(key)
        if value is None:
            table[key] = []
            changed = True
        elif isinstance(value, tuple):
            table[key] = list(value)
            changed = True
        elif not isinstance(value, list):
            return changed
    columns = table['columns']
    rows = table['rows']
    for index, name in enumerate(columns):
        if not isinstance(name, str):
            columns[index] = _text(name)
            changed = True
    for index, row in enumerate(rows):
        if isinstance(row, list):
            cells = row
        else:
            if row is None:
                cells = []
            elif isinstance(row, tuple):
                cells = list(row)
            else:
                cells = [row]
            rows[index] = cells
            changed = True
        for position, cell in enumerate(cells):
            if not isinstance(cell, str):
                cells[position] = _text(cell)
                changed = True
    widest = max((len(cells) for cells in rows), default=0)
    if not columns and widest:
        for number in range(1, widest + 1):
            columns.append('欄位' + str(number))
        changed = True
    width = len(columns)
    for cells in rows:
        if len(cells) < width:
            cells.extend([''] * (width - len(cells)))
            changed = True
        elif len(cells) > width:
            del cells[width:]
            changed = True
    return changed


def migrate(data):
    """開檔與還原共用的資料整理；就地修改 data 並回傳同一個 dict。

    1. 補預設鍵（同 v2.4 Vault.open 第 64 行；鍵存在但值是 None 時也補）。
    2. 筆記與表格的分類是「一般」或沒有分類時改成「未分類」（第 65-67 行）。
    3. 三份分類清單裡的「一般」改成「未分類」（第 68-69 行）。
    4. 每張表格整理成固定形狀（見 _normalize_table）。

    可以重複執行而結果不變；不認得的鍵一律原樣保留。
    data 不是 dict 時丟出 ValueError（資料格式不符）。
    """
    if not isinstance(data, dict):
        raise ValueError('資料格式不符')
    for key, default in DEFAULT_DATA.items():
        if data.get(key) is None:
            data[key] = copy.deepcopy(default)
    for kind in LIBRARY_KINDS:
        for item in _list_of(data, kind):
            if not isinstance(item, dict):
                continue
            if item.get('category', LEGACY_CATEGORY) == LEGACY_CATEGORY:
                item['category'] = UNCATEGORIZED
    for key in CATEGORY_LIST_KEYS:
        if isinstance(data.get(key), list):
            data[key] = _migrate_category_names(data[key])
    for table in _list_of(data, 'tables'):
        if isinstance(table, dict):
            _normalize_table(table)
    return data
