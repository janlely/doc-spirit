/* ExcelJS 预览辅助函数：主线程与 Web Worker 共用。 */
(function (root) {
'use strict';

const EXCEL_MAX_ROWS = 200;
const EXCEL_MAX_COLS = 50;
const EXCEL_MAX_SHEETS = 8;

function esc(value) {
  return String(value).replace(/[&<>"]/g, (char) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[char]
  ));
}

/* ExcelJS 样式解析与 HTML 生成 */
function excelColor(color) {
  if (!color) return '';
  let value = color.argb || color.rgb || '';
  if (typeof value !== 'string') return '';
  value = value.trim();
  if (/^[0-9a-f]{8}$/i.test(value)) value = value.slice(2);
  return /^[0-9a-f]{6}$/i.test(value) ? '#' + value.toLowerCase() : '';
}

function excelBorder(side) {
  const border = side || {};
  const styles = {
    thin: '1px solid', hair: '1px solid',
    medium: '2px solid', mediumDashed: '2px dashed',
    thick: '3px solid', dashed: '1px dashed', dotted: '1px dotted',
    double: '3px double', dashDot: '1px dashed', dashDotDot: '1px dashed',
    slantDashDot: '1px dashed',
  };
  const line = styles[border.style] || '';
  if (!line) return '';
  return line + ' ' + (excelColor(border.color) || '#d0d7de');
}

function excelCellStyle(cell) {
  const parts = [];
  const font = cell.font || {};
  if (font.bold) parts.push('font-weight:600');
  if (font.italic) parts.push('font-style:italic');
  const decorations = [];
  if (font.underline) decorations.push('underline');
  if (font.strike) decorations.push('line-through');
  if (decorations.length) parts.push('text-decoration:' + decorations.join(' '));
  const fontColor = excelColor(font.color);
  if (fontColor) parts.push('color:' + fontColor);
  if (font.size && Number.isFinite(Number(font.size))) {
    const size = Math.max(9, Math.min(32, Number(font.size) * 4 / 3));
    parts.push('font-size:' + Math.round(size * 10) / 10 + 'px');
  }
  const fill = cell.fill || {};
  if (fill.type === 'pattern' && fill.pattern === 'solid') {
    const background = excelColor(fill.fgColor);
    if (background) parts.push('background:' + background);
  }
  const alignment = cell.alignment || {};
  const horizontal = {
    left: 'left', center: 'center', centerContinuous: 'center',
    right: 'right', justify: 'justify', distributed: 'justify', fill: 'left',
  }[alignment.horizontal];
  if (horizontal) parts.push('text-align:' + horizontal);
  const vertical = { top: 'top', middle: 'middle', bottom: 'bottom' }[alignment.vertical];
  if (vertical) parts.push('vertical-align:' + vertical);
  parts.push('white-space:pre-wrap');
  if (alignment.indent) {
    const indent = Math.max(0, Math.min(20, Number(alignment.indent) || 0));
    if (indent) parts.push('padding-left:' + (6 + indent * 9) + 'px');
  }
  const border = cell.border || {};
  for (const side of ['top', 'right', 'bottom', 'left']) {
    const value = excelBorder(border[side]);
    if (value) parts.push('border-' + side + ':' + value);
  }
  return parts.length ? ' style="' + parts.join(';') + '"' : '';
}

function excelFormatKind(format) {
  let code = String(format || '');
  const bracketTime = /\[h+\]/i.test(code);
  code = code.replace(/"[^"]*"/g, '').replace(/\[[^\]]*\]/g, '').replace(/\\./g, '');
  const hasDate = /[yd]/i.test(code);
  const hasTime = bracketTime || /[hs]/i.test(code);
  if (hasDate && hasTime) return 'datetime';
  if (hasTime) return 'time';
  if (hasDate) return 'date';
  return 'datetime';
}

function excelDateText(value, format) {
  const date = value instanceof Date ? value : null;
  if (!date || Number.isNaN(date.getTime())) return String(value == null ? '' : value);
  const kind = excelFormatKind(format);
  const pad = (number) => String(number).padStart(2, '0');
  const time = pad(date.getHours()) + ':' + pad(date.getMinutes()) +
    (/[s]/i.test(String(format || '')) ? ':' + pad(date.getSeconds()) : '');
  const datePart = date.getFullYear() + '-' + pad(date.getMonth() + 1) + '-' + pad(date.getDate());
  if (kind === 'time') return time;
  if (kind === 'date') return datePart;
  return datePart + ' ' + time;
}

function excelNumberText(value, format) {
  if (!Number.isFinite(value)) return String(value);
  let code = String(format || '');
  if (!code || /^general$/i.test(code.trim())) {
    return Number.isInteger(value) ? String(value) : String(Number(value.toPrecision(12)));
  }
  code = code.split(';')[0].replace(/"[^"]*"/g, '').replace(/\[[^\]]*\]/g, '').replace(/\\./g, '');
  const isPercent = code.includes('%');
  let number = isPercent ? value * 100 : value;
  const decimalPart = code.indexOf('.') >= 0 ? code.slice(code.indexOf('.') + 1) : '';
  const decimals = Math.min(10, (decimalPart.match(/[0#]/g) || []).length);
  const grouping = /#,##|0,0/.test(code);
  const sign = number < 0 ? '-' : '';
  let text = Math.abs(number).toFixed(decimals);
  if (grouping) {
    const pieces = text.split('.');
    pieces[0] = pieces[0].replace(/\B(?=(\d{3})+(?!\d))/g, ',');
    text = pieces.join('.');
  }
  const currency = (code.match(/[¥￥$€£]/) || [''])[0];
  return sign + currency + text + (isPercent ? '%' : '');
}

function excelScalarText(value, format) {
  if (value === null || value === undefined) return '';
  if (value instanceof Date) return excelDateText(value, format);
  if (typeof value === 'number') return excelNumberText(value, format);
  if (typeof value === 'boolean') return value ? 'TRUE' : 'FALSE';
  if (typeof value === 'object') {
    if (Array.isArray(value.richText)) {
      return value.richText.map((part) => String((part && part.text) || '')).join('');
    }
    if (value.error) return String(value.error);
    if (value.result !== undefined && value.result !== null) {
      return excelScalarText(value.result, format);
    }
    if (value.text !== undefined) return String(value.text);
  }
  return String(value);
}

function excelCellText(cell) {
  const value = cell.value;
  if (value instanceof Date) return excelDateText(value, cell.numFmt);
  if (value && typeof value === 'object' && (value.formula || value.sharedFormula)) {
    if (value.result !== undefined && value.result !== null) {
      return excelScalarText(value.result, cell.numFmt);
    }
    return '=' + String(value.formula || value.sharedFormula);
  }
  return excelScalarText(value, cell.numFmt);
}

function excelColumnIndex(letters) {
  let index = 0;
  for (const char of String(letters || '').toUpperCase()) {
    if (char < 'A' || char > 'Z') return -1;
    index = index * 26 + (char.charCodeAt(0) - 64);
  }
  return index - 1;
}

function excelColumnName(index) {
  let name = '';
  let value = index + 1;
  while (value > 0) {
    value -= 1;
    name = String.fromCharCode(65 + (value % 26)) + name;
    value = Math.floor(value / 26);
  }
  return name;
}

function excelMergeInfo(sheet, rows, cols) {
  const starts = new Map();
  const covered = new Set();
  const merges = (sheet.model && sheet.model.merges) || [];
  for (const ref of merges) {
    const match = /^\$?([A-Z]+)\$?(\d+):\$?([A-Z]+)\$?(\d+)$/i.exec(String(ref));
    if (!match) continue;
    const top = Number(match[2]);
    const left = excelColumnIndex(match[1]);
    const bottom = Number(match[4]);
    const right = excelColumnIndex(match[3]);
    if (top < 1 || left < 0 || bottom < top || right < left) continue;
    const maxRow = Math.min(bottom, rows);
    const maxCol = Math.min(right, cols);
    if (top > maxRow || left > maxCol) continue;
    starts.set(top + ':' + left, {
      rowSpan: Math.max(1, maxRow - top + 1),
      colSpan: Math.max(1, maxCol - left + 1),
    });
    for (let row = top; row <= maxRow; row += 1) {
      for (let col = left; col <= maxCol; col += 1) {
        if (row !== top || col !== left) covered.add(row + ':' + col);
      }
    }
  }
  return { starts, covered };
}

function excelSheetHtml(sheet) {
  const totalRows = Math.max(sheet.actualRowCount || 0, sheet.rowCount || 0, 1);
  const totalCols = Math.max(sheet.actualColumnCount || 0, sheet.columnCount || 0, 1);
  const rows = Math.min(totalRows, EXCEL_MAX_ROWS);
  const cols = Math.min(totalCols, EXCEL_MAX_COLS);
  const truncated = totalRows > rows || totalCols > cols;
  const mergeInfo = excelMergeInfo(sheet, rows, cols);
  const widths = [];
  for (let col = 1; col <= cols; col += 1) {
    const width = Number(sheet.getColumn(col).width) || 8.43;
    widths.push(Math.max(42, Math.min(360, Math.round(width * 7 + 10))));
  }
  const totalWidth = 46 + widths.reduce((sum, width) => sum + width, 0);
  const parts = ['<div class="xlsx-table-wrap"><table class="xlsx-table exceljs-table" style="width:' +
    totalWidth + 'px;table-layout:fixed"><colgroup><col style="width:46px">'];
  widths.forEach((width) => parts.push('<col style="width:' + width + 'px">'));
  parts.push('</colgroup><thead><tr><th class="xlsx-corner"></th>');
  for (let col = 0; col < cols; col += 1) parts.push('<th>' + excelColumnName(col) + '</th>');
  parts.push('</tr></thead><tbody>');
  for (let rowIndex = 1; rowIndex <= rows; rowIndex += 1) {
    const row = sheet.getRow(rowIndex);
    const height = Number(row.height);
    parts.push('<tr' + (height > 0 ? ' style="height:' + Math.round(height * 4 / 3) + 'px"' : '') + '>');
    parts.push('<th class="xlsx-rownum">' + rowIndex + '</th>');
    for (let col = 0; col < cols; col += 1) {
      const key = rowIndex + ':' + col;
      if (mergeInfo.covered.has(key)) continue;
      const cell = sheet.getCell(rowIndex, col + 1);
      const merge = mergeInfo.starts.get(key);
      const span = merge
        ? (merge.rowSpan > 1 ? ' rowspan="' + merge.rowSpan + '"' : '') +
          (merge.colSpan > 1 ? ' colspan="' + merge.colSpan + '"' : '')
        : '';
      parts.push('<td' + span + excelCellStyle(cell) + '>' + esc(excelCellText(cell)) + '</td>');
    }
    parts.push('</tr>');
  }
  parts.push('</tbody></table></div>');
  if (truncated) {
    parts.push('<div class="xlsx-note">内容过长，仅显示前 ' + EXCEL_MAX_ROWS + ' 行、前 ' +
      EXCEL_MAX_COLS + ' 列。</div>');
  }
  return parts.join('');
}

function buildExcelPreview(workbook) {
  const allSheets = workbook.worksheets || [];
  const sheets = allSheets.slice(0, EXCEL_MAX_SHEETS).map((sheet) => ({
    name: sheet.name,
    html: excelSheetHtml(sheet),
  }));
  return {
    sheets,
    truncated_sheets: Math.max(0, allSheets.length - EXCEL_MAX_SHEETS),
  };
}

root.DocSpiritExcel = { buildExcelPreview };
})(typeof self !== 'undefined' ? self : this);
