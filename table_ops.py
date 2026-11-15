# -*- coding: utf-8 -*-
"""表格欄列運算（v2.5 規格 7.1）。

全部是純函式：不匯入 tkinter、不讀寫檔案、不存檔。會改資料的函式都直接修改
傳入的 table dict，由呼叫端（表格編輯器）決定什麼時候存檔。

表格的形狀（規格第 6 節，與 v2.4 相同）：
    {'name': 字串, 'category': 字串, 'columns': [字串, ...], 'rows': [[字串, ...], ...]}
儲存格一律是字串；整理過（normalize）之後每一列的格數等於欄數，而且至少有 1 欄。

位置（索引）的規則：全部從 0 開始，負數一律不當成「從後面數」。
  1. 一批位置（delete_rows、delete_columns、rows_as_text）：順序不拘、可以重複，
     也可以只給單一個整數；超出範圍的直接略過，回傳值只反映實際處理到的部分。
  2. 指向「既有的欄」的單一位置（rename_column 的 index、move_column 的 index、
     set_cell 的 col）：超出範圍丟 IndexError。
  3. 「要放到哪裡」的位置（add_column 的 index、insert_rows 的 index、
     move_column 的 new_index）：超出範圍時自動收進合法範圍（小於 0 當 0，太大當最後）。
  4. set_cell、paste_block（overwrite）、count_overwrites 的 row 可以超過最後一列
     （寫入時自動補空白列）；row 或 col 是負數丟 IndexError。
  5. 位置不是整數丟 TypeError。

回傳值：會改資料的函式，回傳值為「真」就代表表格有被改動。例外只有兩個：
add_column 回傳新欄的位置（可能是 0），paste_block 回傳統計用的 dict（要看裡面的數字）。

會改資料的函式一開始都會先呼叫 normalize，所以列太短、太長或含有非字串的舊資料
也能安全處理；只讀資料的函式（validate_column_name、unique_column_name、
count_overwrites、to_csv_text、rows_as_text、copy_state）不會改動傳入的表格。

另外提供 clean_text：把輸入框讀回來的文字裡「落單的代理字元」（被刪掉一半的表情符號）
拿掉。它和表格的形狀無關，放在這裡是因為這個模組沒有任何相依，主程式與表格編輯器都能用。
"""
import copy
import csv
import io
import operator
import re

__all__ = [
    'ColumnShortageError',
    'normalize',
    'validate_column_name',
    'unique_column_name',
    'add_column',
    'rename_column',
    'delete_columns',
    'move_column',
    'insert_rows',
    'delete_rows',
    'set_cell',
    'parse_clipboard',
    'paste_block',
    'count_overwrites',
    'to_csv_text',
    'rows_from_csv_text',
    'copy_state',
    'restore_state',
    'rows_as_text',
    'clean_text',
]

# 表格沒有分類時使用的預設分類（與 v2.4 相同）。
DEFAULT_CATEGORY = '未分類'
# 自動產生欄名時的預設名稱。
DEFAULT_COLUMN_NAME = '新欄位'
# 表格完全沒有欄位時，normalize 補上的欄名開頭（欄位1、欄位2…）。
FALLBACK_COLUMN_PREFIX = '欄位'
# paste_block 支援的兩種貼上方式。
PASTE_MODES = ('overwrite', 'append')

# 複製狀態時可以直接沿用、不必再深層複製的型別。
_IMMUTABLE_TYPES = (str, int, float, bool, type(None))
# 剪貼簿文字裡，一格結束的地方：Tab 或換行。
_CELL_END = re.compile('[\t\r\n]')
_CELL_END_CHARS = '\t\r\n'
# 落單的代理字元（U+D800～U+DFFF）：不是完整的字，無法用 UTF-8 編碼，存檔時會出錯。
_LONE_SURROGATE = re.compile('[\ud800-\udfff]')


class ColumnShortageError(ValueError):
    """貼上的資料比現有欄位寬，而且沒有允許自動加欄時丟出（它是 ValueError 的一種）。

    needed 是需要的欄數，available 是目前的欄數；錯誤訊息裡也會寫出這兩個數字。
    """

    def __init__(self, needed, available):
        """記下需要的欄數與目前的欄數，並組出給使用者看的訊息。"""
        super().__init__(f'貼上的資料需要 {needed} 欄，目前只有 {available} 欄。')
        self.needed = needed
        self.available = available


# ---------------------------------------------------------------------------
# 文字整理（表格以外的輸入欄位也共用）
# ---------------------------------------------------------------------------

def clean_text(value, replacement=''):
    """把文字裡「落單的代理字元」（U+D800～U+DFFF）拿掉，回傳可以安全存檔的文字。

    為什麼需要：Windows 上 Tk 的單行輸入框把一個表情符號（或罕用漢字）算成兩個位置，
    按一次 Backspace 只刪掉一半，或把游標停在中間再打字，讀回來的文字就會夾著半個字。
    這種文字無法用 UTF-8 編碼，一旦進到資料裡，之後每一次存檔都會失敗。

    - 完整的表情符號與罕用漢字是一個完整的字，不受影響。
    - replacement 是用來取代壞字的文字：預設直接拿掉（輸入欄位用）；
      存檔與匯出的最後一道防線用替代字元（U+FFFD），讓人看得出那裡原本有東西。
    - 不是字串的值原樣回傳（None 還是 None）。沒有壞字時回傳原本的同一個字串。
    """
    if not isinstance(value, str):
        return value
    if value.isascii() or not _LONE_SURROGATE.search(value):
        return value
    return _LONE_SURROGATE.sub(replacement, value)


# ---------------------------------------------------------------------------
# 內部小工具
# ---------------------------------------------------------------------------

def _text(value):
    """把任何值轉成儲存格用的字串：None 變空字串，其他型別用 str() 轉換。"""
    if isinstance(value, str):
        return value
    if value is None:
        return ''
    return str(value)


def _normalize_newlines(text):
    """把儲存格裡的 CRLF 與單獨的 CR 統一成 LF（換行只留一種寫法）。"""
    if '\r' not in text:
        return text
    return text.replace('\r\n', '\n').replace('\r', '\n')


def _as_int(value, label):
    """把位置或數量轉成整數；不是整數時丟 TypeError（label 用在錯誤訊息裡）。"""
    try:
        return operator.index(value)
    except TypeError:
        raise TypeError(f'{label}必須是整數。') from None


def _row_to_list(row):
    """把「不是 list 的一列」轉成 list：tuple 照樣展開，None 變空列，其他單一值當成第一格。"""
    if isinstance(row, tuple):
        return list(row)
    if row is None:
        return []
    return [row]


def _valid_indexes(indexes, limit):
    """整理一批位置：去掉重複的與超出 0..limit-1 的，回傳由小到大排好的清單。

    indexes 可以是任何可以逐一取出的東西（list、tuple、set…），也可以是單一個整數或 None。
    裡面有不是整數的東西時丟 TypeError。
    """
    if indexes is None:
        return []
    if isinstance(indexes, int):
        indexes = [indexes]
    found = set()
    for value in indexes:
        position = _as_int(value, '位置')
        if 0 <= position < limit:
            found.add(position)
    return sorted(found)


def _clamp_position(index, limit, label):
    """把「要放到哪裡」的位置收進 0..limit：None 表示最後，小於 0 當 0，太大當最後。"""
    if index is None:
        return limit
    position = _as_int(index, label)
    if position < 0:
        return 0
    if position > limit:
        return limit
    return position


def _existing_column(columns, index):
    """確認 index 指向一個既有的欄，回傳整數位置；超出範圍丟 IndexError。"""
    position = _as_int(index, '欄位位置')
    if not 0 <= position < len(columns):
        raise IndexError(f'欄位位置 {position} 超出範圍（目前共 {len(columns)} 欄，位置從 0 開始）。')
    return position


def _start_position(value, label):
    """確認貼上或寫入的起點是不小於 0 的整數，回傳整數；負數丟 IndexError。"""
    position = _as_int(value, label)
    if position < 0:
        raise IndexError(f'{label}不可以是負數（收到 {position}）。')
    return position


def _name_error(names, name, ignore_index=None):
    """檢查欄名能不能用：回傳錯誤訊息，沒有問題回傳 None。

    names 是目前所有的欄名；ignore_index 是改名時「自己那一欄」的位置，比對時跳過。
    比對前會去掉前後空白，所以只差前後空白的名稱也算重複。
    訊息裡故意不帶欄名：add_column、rename_column 會用同一段訊息丟 ValueError，
    萬一沒被接住而進了錯誤記錄檔，也不會把資料檔裡的內容寫出去。
    """
    if not isinstance(name, str):
        return '欄位名稱必須是文字。'
    wanted = name.strip()
    if not wanted:
        return '欄位名稱不可空白。'
    for position, existing in enumerate(names):
        if position == ignore_index:
            continue
        if existing.strip() == wanted:
            return '已經有同名的欄位，請換一個名稱。'
    return None


def _free_name(names, base):
    """在既有欄名 names 之外找一個沒用過的名稱：先試 base，再試 base2、base3…"""
    used = {name.strip() for name in names}
    if base not in used:
        return base
    number = 2
    while f'{base}{number}' in used:
        number += 1
    return f'{base}{number}'


def _clean_block(block):
    """把要貼上的資料整理成「字串清單的清單」，不改動原本的 block。

    None 當成沒有資料；每一列的 None 變空字串、其他型別轉字串。
    直接傳整段文字進來是寫錯了（會被拆成一個字一列），所以丟 TypeError。
    """
    if block is None:
        return []
    if isinstance(block, str):
        raise TypeError('block 必須是二維清單，文字請先用 parse_clipboard 轉換。')
    cleaned = []
    for row in block:
        if isinstance(row, (list, tuple)):
            cleaned.append([_text(cell) for cell in row])
        elif row is None:
            cleaned.append([])
        else:
            cleaned.append([_text(row)])
    return cleaned


def _copy_cells(cells):
    """複製一列（或欄名清單）：字串這類不可變的值直接沿用，其他的做深層複製。"""
    if not isinstance(cells, (list, tuple)):
        return copy.deepcopy(cells)
    return [cell if isinstance(cell, _IMMUTABLE_TYPES) else copy.deepcopy(cell) for cell in cells]


def _normalized_copy(table):
    """回傳整理過的表格副本（只含欄名與所有列），原本的表格完全不會被改動。

    只讀資料的函式用它來取得「normalize 之後會看到的樣子」。
    """
    snapshot = copy_state(table)
    normalize(snapshot)
    return snapshot


def _effective_column_names(table):
    """不改動表格，回傳 normalize 之後會有的欄名清單。"""
    columns = table.get('columns')
    if isinstance(columns, (list, tuple)) and columns:
        return [_text(name) for name in columns]
    return _normalized_copy(table)['columns']


def _replace_list(table, key, items):
    """把 table[key] 的內容換成 items；原本就是 list 時就地替換，保留同一個清單物件。"""
    current = table.get(key)
    if isinstance(current, list):
        current[:] = items
    else:
        table[key] = items


def _quote_cell(text):
    """複製用：內容含 Tab、換行，或以雙引號開頭時，用 Excel 的寫法包進雙引號（裡面的雙引號寫兩次）。"""
    if text.startswith('"') or '\t' in text or '\n' in text or '\r' in text:
        return '"' + text.replace('"', '""') + '"'
    return text


def _read_quoted_cell(text, start):
    """讀一個用雙引號包住的儲存格（Excel 複製含換行的儲存格時的寫法）。

    start 指向開頭的雙引號。成功時回傳 (內容, 下一個要讀的位置)，連續兩個雙引號代表一個雙引號。
    引號沒有關上，或關上之後不是緊接 Tab、換行或文字結尾時回傳 None，
    呼叫端會把這一格當成一般文字，避免一個落單的引號吃掉後面所有資料。
    """
    pieces = []
    position = start + 1
    length = len(text)
    while True:
        quote = text.find('"', position)
        if quote < 0:
            return None
        pieces.append(text[position:quote])
        if text.startswith('"', quote + 1):
            pieces.append('"')
            position = quote + 2
            continue
        after = quote + 1
        if after >= length or text[after] in _CELL_END_CHARS:
            return _normalize_newlines(''.join(pieces)), after
        return None


# ---------------------------------------------------------------------------
# 整理
# ---------------------------------------------------------------------------

def normalize(table):
    """把表格整理成標準形狀；有改動回傳 True，本來就正確回傳 False。可以重複執行。

    - 補齊缺少的鍵：name（空字串）、category（未分類）、columns、rows。
    - 欄名與儲存格：None 轉空字串、其他型別轉字串。
    - 每一列補空字串或截短到剛好等於欄數（多出來的格子會被丟掉）。
    - 不是 list 的列：tuple 轉 list、None 變空白列、其他單一值當成第一格。
    - 完全沒有欄位時，依最寬的一列補上「欄位1、欄位2…」（至少 1 欄），
      這樣既有的資料不會因為截短而消失，也維持「至少 1 欄」。
    - 不會動到重複或空白的既有欄名，也不會動到其他額外的鍵。
    """
    changed = False

    name = table.get('name')
    if not isinstance(name, str):
        table['name'] = _text(name)
        changed = True

    category = table.get('category')
    if not isinstance(category, str):
        table['category'] = DEFAULT_CATEGORY if category is None else str(category)
        changed = True

    columns = table.get('columns')
    if not isinstance(columns, list):
        columns = list(columns) if isinstance(columns, tuple) else []
        table['columns'] = columns
        changed = True
    for position, column in enumerate(columns):
        if not isinstance(column, str):
            columns[position] = _text(column)
            changed = True

    rows = table.get('rows')
    if not isinstance(rows, list):
        rows = list(rows) if isinstance(rows, tuple) else []
        table['rows'] = rows
        changed = True
    for position, row in enumerate(rows):
        if not isinstance(row, list):
            rows[position] = _row_to_list(row)
            changed = True

    if not columns:
        widest = max((len(row) for row in rows), default=0)
        for number in range(1, max(widest, 1) + 1):
            columns.append(f'{FALLBACK_COLUMN_PREFIX}{number}')
        changed = True

    width = len(columns)
    for row in rows:
        if len(row) > width:
            del row[width:]
            changed = True
        elif len(row) < width:
            row.extend([''] * (width - len(row)))
            changed = True
        for position, cell in enumerate(row):
            if not isinstance(cell, str):
                row[position] = _text(cell)
                changed = True
    return changed


# ---------------------------------------------------------------------------
# 欄
# ---------------------------------------------------------------------------

def validate_column_name(table, name, ignore_index=None):
    """檢查欄名能不能用：回傳給使用者看的錯誤訊息，可以用就回傳 None。不改動表格。

    不允許：不是文字、空白（只有空白字元也算）、與其他欄重複。
    比對前先去掉前後空白（含全形空白），所以「數量」與「 數量 」算同一個名稱。
    ignore_index 是改名時自己那一欄的位置，比對時會跳過它。
    """
    return _name_error(_effective_column_names(table), name, ignore_index)


def unique_column_name(table, base='新欄位'):
    """回傳一個目前沒有用到的欄名：base 沒人用就回傳 base，否則回傳 base2、base3…。不改動表格。

    base 會先去掉前後空白；空白或不是文字時改用「新欄位」。
    """
    wanted = base.strip() if isinstance(base, str) else ''
    if not wanted:
        wanted = DEFAULT_COLUMN_NAME
    return _free_name(_effective_column_names(table), wanted)


def add_column(table, name, index=None):
    """在 index 的位置加一欄（預設加在最後），每一列在同一個位置補空字串。回傳新欄的位置。

    欄名會去掉前後空白再存；欄名不能用（空白、重複）時丟 ValueError，表格不變。
    index 超出範圍時自動收進合法範圍（小於 0 當 0，太大當最後）。
    """
    normalize(table)
    columns = table['columns']
    error = _name_error(columns, name)
    if error:
        raise ValueError(error)
    position = _clamp_position(index, len(columns), '欄位位置')
    columns.insert(position, name.strip())
    for row in table['rows']:
        row.insert(position, '')
    return position


def rename_column(table, index, new_name):
    """把第 index 欄改名，資料完全保留。名稱真的有變回傳 True，和原本一樣回傳 False。

    新名稱會去掉前後空白再存；不能用（空白、與其他欄重複）時丟 ValueError。
    index 超出範圍丟 IndexError。
    """
    normalize(table)
    columns = table['columns']
    position = _existing_column(columns, index)
    error = _name_error(columns, new_name, ignore_index=position)
    if error:
        raise ValueError(error)
    wanted = new_name.strip()
    if columns[position] == wanted:
        return False
    columns[position] = wanted
    return True


def delete_columns(table, indexes):
    """刪除多欄以及每一列對應的儲存格，回傳實際刪除的欄數。

    indexes 順序不拘、可以重複；超出範圍的略過。
    至少要留 1 欄：如果會把所有欄刪光就丟 ValueError，表格不變。
    """
    normalize(table)
    columns = table['columns']
    targets = _valid_indexes(indexes, len(columns))
    if not targets:
        return 0
    if len(targets) >= len(columns):
        raise ValueError('至少要保留 1 個欄位，不能把所有欄位都刪除。')
    drop = set(targets)
    columns[:] = [name for position, name in enumerate(columns) if position not in drop]
    for row in table['rows']:
        row[:] = [cell for position, cell in enumerate(row) if position not in drop]
    return len(targets)


def move_column(table, index, new_index):
    """把第 index 欄搬到 new_index 的位置（搬完之後它就在 new_index），每一列的資料跟著走。

    有搬動回傳 True，位置沒變回傳 False。
    index 超出範圍丟 IndexError；new_index 超出範圍時收進合法範圍，
    所以「最左邊的欄再往左移」不會出錯，只是不動並回傳 False。
    """
    normalize(table)
    columns = table['columns']
    source = _existing_column(columns, index)
    target = _clamp_position(new_index, len(columns) - 1, '欄位位置')
    if target == source:
        return False
    columns.insert(target, columns.pop(source))
    for row in table['rows']:
        row.insert(target, row.pop(source))
    return True


# ---------------------------------------------------------------------------
# 列與儲存格
# ---------------------------------------------------------------------------

def insert_rows(table, index, count=1):
    """在 index 的位置插入 count 列空白列（index=None 表示加在最後）。回傳新列的位置清單。

    index 超出範圍時自動收進合法範圍；count 小於 1 時不做事並回傳空清單。
    每一列都是獨立的清單，格數等於欄數。
    """
    normalize(table)
    rows = table['rows']
    amount = _as_int(count, '列數')
    position = _clamp_position(index, len(rows), '列位置')
    if amount < 1:
        return []
    width = len(table['columns'])
    rows[position:position] = [[''] * width for _ in range(amount)]
    return list(range(position, position + amount))


def delete_rows(table, indexes):
    """刪除多列，回傳實際刪除的列數。

    indexes 順序不拘、可以重複；超出範圍的（包含負數）略過，不會刪錯列。
    """
    normalize(table)
    rows = table['rows']
    targets = _valid_indexes(indexes, len(rows))
    if not targets:
        return 0
    drop = set(targets)
    rows[:] = [row for position, row in enumerate(rows) if position not in drop]
    return len(targets)


def set_cell(table, row, col, value):
    """寫入一格。表格有改動回傳 True；內容和原本一樣回傳 False（呼叫端就不必存檔）。

    value 的 None 會存成空字串，其他型別轉成字串。
    row 超過最後一列時自動補空白列到那一列為止；但要寫的是空字串時不補列、回傳 False，
    這樣在最後一列之後按 Enter 而沒有輸入內容，不會多出空白列。
    col 超出範圍、row 或 col 是負數丟 IndexError（此時不會補列）。
    """
    normalize(table)
    columns = table['columns']
    rows = table['rows']
    row_position = _start_position(row, '列位置')
    col_position = _existing_column(columns, col)
    text = _text(value)
    if row_position >= len(rows):
        if text == '':
            return False
        while len(rows) <= row_position:
            rows.append([''] * len(columns))
    target = rows[row_position]
    if target[col_position] == text:
        return False
    target[col_position] = text
    return True


# ---------------------------------------------------------------------------
# 剪貼簿
# ---------------------------------------------------------------------------

def parse_clipboard(text):
    """把剪貼簿文字切成二維清單（列的清單，每一列是儲存格字串的清單）。

    - 同一列的儲存格用 Tab 分隔；列用 CRLF、LF 或 CR 分隔。
    - 最後面的一個換行不會多產生一列空白列（Excel 複製時一定會帶一個）；
      中間的空行會保留成只有一格空字串的列。
    - 以雙引號開頭、而且引號有正確關上的儲存格照 Excel 的規則處理：
      裡面可以有換行與 Tab，連續兩個雙引號代表一個雙引號；格內的換行統一成 LF。
    - 引號沒有關上，或關上之後還接著其他文字時，整格當成一般文字（引號保留）。
    - 各列的格數可以不同，不會自動補齊。空字串或不是文字時回傳空清單。
    """
    if not isinstance(text, str) or text == '':
        return []
    rows = []
    row = []
    position = 0
    length = len(text)
    while True:
        quoted = None
        if text.startswith('"', position):
            quoted = _read_quoted_cell(text, position)
        if quoted is not None:
            value, position = quoted
        else:
            match = _CELL_END.search(text, position)
            end = match.start() if match else length
            value = text[position:end]
            position = end
        row.append(value)
        if position >= length:
            rows.append(row)
            break
        if text[position] == '\t':
            position += 1
            continue
        if text.startswith('\r\n', position):
            position += 2
        else:
            position += 1
        rows.append(row)
        row = []
        if position >= length:
            break
    return rows


def paste_block(table, row, col, block, mode='overwrite', add_columns=False):
    """把二維清單 block 貼進表格，回傳統計。

    mode='overwrite'：從 (row, col) 開始覆蓋；列不足自動補（block 有幾列，就補到那幾列都存在）。
    mode='append'：加在最後成為新列，一律從第 0 欄開始放；這時 row 與 col 不使用，可以傳 None。
    block 各列的格數可以不同：只寫入有給的格子，其他格子不動。

    欄不足時：add_columns=False 丟 ColumnShortageError（ValueError 的一種，訊息含需要的欄數），
    表格不變；add_columns=True 自動在最後加欄，欄名是「新欄位、新欄位2…」。

    回傳 {'rows_added', 'columns_added', 'cells_changed', 'cells_overwritten'}：
    cells_changed 是內容真的有變的格數；cells_overwritten 是其中「原本不是空字串」的格數
    （和 count_overwrites 算出來的一樣）。四個數字都是 0 代表表格沒有任何改動。
    mode 不是這兩種丟 ValueError；overwrite 的 row 或 col 是負數丟 IndexError。
    """
    if mode not in PASTE_MODES:
        raise ValueError(f'不支援的貼上方式：{mode!r}（只能是 overwrite 或 append）。')
    cells = _clean_block(block)
    if mode == 'overwrite':
        start_row = _start_position(row, '列位置')
        start_col = _start_position(col, '欄位位置')
    normalize(table)
    columns = table['columns']
    rows = table['rows']
    if mode == 'append':
        start_row = len(rows)
        start_col = 0
    result = {'rows_added': 0, 'columns_added': 0, 'cells_changed': 0, 'cells_overwritten': 0}
    if not cells:
        return result

    widest = max(len(block_row) for block_row in cells)
    needed = start_col + widest if widest else 0
    if needed > len(columns):
        if not add_columns:
            raise ColumnShortageError(needed, len(columns))
        while len(columns) < needed:
            columns.append(_free_name(columns, DEFAULT_COLUMN_NAME))
            for existing_row in rows:
                existing_row.append('')
            result['columns_added'] += 1

    rows_before = len(rows)
    last_row = start_row + len(cells) - 1
    while len(rows) <= last_row:
        rows.append([''] * len(columns))
    result['rows_added'] = len(rows) - rows_before

    for offset, block_row in enumerate(cells):
        target = rows[start_row + offset]
        for inner, value in enumerate(block_row):
            position = start_col + inner
            old = target[position]
            if old == value:
                continue
            if old != '':
                result['cells_overwritten'] += 1
            target[position] = value
            result['cells_changed'] += 1
    return result


def count_overwrites(table, row, col, block):
    """回傳覆蓋貼上（overwrite）會蓋掉多少個非空白儲存格，給確認框使用。不改動表格。

    只計算「原本不是空字串，而且貼上後內容會不一樣」的格子；
    貼上相同內容不算，用空字串蓋掉既有內容則算。
    超出現有列或現有欄的部分原本沒有資料，所以不計入。
    結果與 paste_block(...) 回傳的 cells_overwritten 相同。row 或 col 是負數丟 IndexError。
    """
    cells = _clean_block(block)
    start_row = _start_position(row, '列位置')
    start_col = _start_position(col, '欄位位置')
    snapshot = _normalized_copy(table)
    width = len(snapshot['columns'])
    rows = snapshot['rows']
    count = 0
    for offset, block_row in enumerate(cells):
        row_position = start_row + offset
        if row_position >= len(rows):
            break
        existing = rows[row_position]
        for inner, value in enumerate(block_row):
            position = start_col + inner
            if position >= width:
                break
            old = existing[position]
            if old != '' and old != value:
                count += 1
    return count


def rows_as_text(table, row_indexes, col_indexes=None):
    """把指定的列轉成 Tab 分隔的文字，給複製使用。不改動表格。

    row_indexes、col_indexes 順序不拘、可以重複，超出範圍的略過；
    輸出一律照表格裡的順序。col_indexes=None 表示所有欄。
    內容含 Tab、換行或以雙引號開頭的儲存格，會用 Excel 的寫法包進雙引號，
    所以貼回來（parse_clipboard）能還原成原本的內容。
    只有一列時結尾不加換行（複製單一儲存格貼到別處不會多一個換行）；
    兩列以上時每一列後面都加一個換行（和 Excel 一樣）。沒有可以輸出的內容時回傳空字串。
    """
    snapshot = _normalized_copy(table)
    rows = snapshot['rows']
    row_list = _valid_indexes(row_indexes, len(rows))
    if col_indexes is None:
        col_list = list(range(len(snapshot['columns'])))
    else:
        col_list = _valid_indexes(col_indexes, len(snapshot['columns']))
    if not row_list or not col_list:
        return ''
    lines = []
    for row_position in row_list:
        source = rows[row_position]
        lines.append('\t'.join(_quote_cell(source[position]) for position in col_list))
    if len(lines) == 1:
        return lines[0]
    return '\n'.join(lines) + '\n'


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------

def to_csv_text(table):
    """把表格轉成 CSV 文字：第一列是欄名，接著是所有資料列。不改動表格。

    每一列用 LF 結尾、不含 BOM。寫檔時建議用 encoding='utf-8-sig'（Excel 才認得中文）；
    因為列尾是 LF，寫檔時不論有沒有指定 newline=''，都不會產生重複的 CR。
    含逗號、雙引號或換行的儲存格會照 CSV 規則加上雙引號。
    """
    snapshot = _normalized_copy(table)
    buffer = io.StringIO(newline='')
    writer = csv.writer(buffer, lineterminator='\n')
    writer.writerow(snapshot['columns'])
    writer.writerows(snapshot['rows'])
    return buffer.getvalue()


def rows_from_csv_text(text, header=None):
    """把 CSV 文字轉成二維清單並回傳，不會改動任何表格（要加進表格請再呼叫 paste_block）。

    - 開頭的 BOM 會去掉；列尾可以是 CRLF、LF 或 CR；完全空白的行略過。
    - 儲存格內的換行統一成 LF；各列的格數可以不同。
    - 預設會把第一列（通常是欄名）一起回傳。若傳入 header（欄名清單，例如 table['columns']），
      而且第一列去掉前後空白後和它完全相同，就略過第一列，
      這樣匯入自己匯出的檔案時，欄名不會變成一筆資料。
    - 內容無法解析時丟 ValueError。空字串或不是文字時回傳空清單。
    """
    if not isinstance(text, str) or text == '':
        return []
    if text.startswith('﻿'):
        text = text[1:]
    try:
        parsed = list(csv.reader(io.StringIO(text, newline='')))
    except csv.Error as error:
        raise ValueError(f'CSV 內容無法解析：{error}') from error
    rows = []
    for parsed_row in parsed:
        if not parsed_row:
            continue
        rows.append([_normalize_newlines(cell) for cell in parsed_row])
    if header is not None and rows:
        wanted = [_text(name).strip() for name in header]
        if [cell.strip() for cell in rows[0]] == wanted:
            del rows[0]
    return rows


# ---------------------------------------------------------------------------
# 復原
# ---------------------------------------------------------------------------

def copy_state(table):
    """復原用：把欄名與所有列完整複製一份（深層複製），回傳 {'columns': [...], 'rows': [[...], ...]}。

    之後再怎麼修改表格，都不會影響這份複本。表格名稱與分類不在複本裡。不改動表格。
    """
    columns = table.get('columns')
    rows = table.get('rows')
    state_columns = _copy_cells(columns) if isinstance(columns, (list, tuple)) else []
    state_rows = [_copy_cells(row) for row in rows] if isinstance(rows, (list, tuple)) else []
    return {'columns': state_columns, 'rows': state_rows}


def restore_state(table, state):
    """復原用：把表格的欄名與所有列換回 copy_state 當時的樣子。有改動回傳 True，本來就一樣回傳 False。

    還原時會再複製一次，所以同一份 state 可以重複使用，還原後修改表格也不會動到 state。
    表格名稱、分類與其他鍵不會被動到。state 的格式不對時丟 ValueError，表格不變。
    """
    if not isinstance(state, dict):
        raise ValueError('復原資料的格式不正確。')
    if not isinstance(state.get('columns'), list) or not isinstance(state.get('rows'), list):
        raise ValueError('復原資料的格式不正確。')
    new_columns = _copy_cells(state['columns'])
    new_rows = [_copy_cells(row) for row in state['rows']]
    changed = table.get('columns') != new_columns or table.get('rows') != new_rows
    _replace_list(table, 'columns', new_columns)
    _replace_list(table, 'rows', new_rows)
    return changed
