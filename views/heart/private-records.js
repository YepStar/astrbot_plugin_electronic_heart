import {button, element, field} from './ui.js'

const repeats = {none: '不重复', daily: '每天', weekly: '每周', monthly: '每月', yearly: '每年'}
const beijing = new Intl.DateTimeFormat('sv-SE', {timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'short'})

function stamp(seconds) {
  return seconds ? beijing.format(new Date(seconds * 1000)) : ''
}

function choice(options, selected) {
  const select = element('select')
  for (const [key, label] of Object.entries(options)) select.add(new Option(label, key))
  select.value = selected
  return select
}

export function memoBoard(rows, modify) {
  const root = element('section', 'private-board')
  const summary = element('div', 'card-head')
  const copy = element('div')
  copy.append(element('h3', '', '备忘便签'), element('p', 'muted', '到期时间使用北京时间。已开启提醒的便签在允许触达的时段送达。'))
  const add = button('新建便签', 'primary')
  summary.append(copy, add)
  const editor = element('div', 'memo-editor')
  const list = element('div', 'compact-list')
  const status = element('p', 'muted')
  status.setAttribute('role', 'status')
  let pending = false

  async function apply(payload) {
    if (pending) return false
    pending = true
    root.inert = true
    status.textContent = ''
    try {
      const result = await modify(payload)
      if (!result) return false
      rows = result.memo_notes
      render()
      return true
    } catch (error) {
      status.textContent = error.message || '便签保存失败'
      return false
    } finally {
      pending = false
      root.inert = false
    }
  }

  function edit(row = {}) {
    const form = element('form', 'fields')
    const title = element('input')
    title.maxLength = 60
    title.value = row.title || ''
    const body = element('textarea')
    body.maxLength = 800
    body.rows = 3
    body.value = row.content || ''
    const due = element('input')
    due.type = 'datetime-local'
    due.value = stamp(row.due_at).replace(' ', 'T')
    const repeat = choice(repeats, row.repeat || 'none')
    const reminder = element('input')
    reminder.type = 'checkbox'
    reminder.checked = !!row.remind_enabled
    const controls = element('div', 'record-controls')
    const save = element('button', 'primary', '保存便签')
    save.type = 'submit'
    const cancel = button('取消')
    cancel.onclick = () => editor.replaceChildren()
    controls.append(save, cancel)
    form.append(field('标题', title), field('内容', body), field('到期时间（北京）', due), field('重复', repeat),
      field('到期私聊提醒', reminder), controls)
    form.onsubmit = async event => {
      event.preventDefault()
      const payload = {action: 'save', id: row.id, title: title.value, content: body.value, repeat: repeat.value,
        due_at: due.value ? Date.parse(due.value + '+08:00') / 1000 : 0, remind_enabled: reminder.checked}
      if (await apply(payload)) editor.replaceChildren()
    }
    editor.replaceChildren(form)
    title.focus()
  }

  function render() {
    list.replaceChildren()
    for (const row of rows) {
      const entry = element('article', 'entry')
      const heading = element('header')
      heading.append(element('strong', '', row.title || '便签'),
        element('small', 'muted', [row.pinned && '已置顶', row.status === 'completed' && '已完成',
          stamp(row.due_at), row.repeat !== 'none' && repeats[row.repeat], row.remind_enabled && '私聊提醒'].filter(Boolean).join(' · ')))
      const actions = element('div', 'record-controls')
      const update = button('编辑')
      update.onclick = () => edit(row)
      const pin = button(row.pinned ? '取消置顶' : '置顶')
      pin.onclick = () => apply({action: row.pinned ? 'unpin' : 'pin', id: row.id})
      const complete = button(row.status === 'completed' ? '恢复' : '完成')
      complete.onclick = () => apply({action: row.status === 'completed' ? 'reopen' : 'complete', id: row.id})
      const remove = button('删除', 'danger')
      remove.onclick = () => {
        remove.textContent = '确认删除'
        remove.onclick = () => apply({action: 'delete', id: row.id})
      }
      actions.append(update, pin, complete, remove)
      entry.append(heading)
      if (row.content) entry.append(element('p', 'record-body', row.content))
      entry.append(actions)
      list.append(entry)
    }
    if (!rows.length) list.append(element('p', 'empty', '还没有便签。'))
  }

  add.onclick = () => edit()
  root.append(summary, editor, status, list)
  render()
  return root
}

export function diagnosticBlock(report, update) {
  const box = element('section', 'diagnostic-report')
  box.append(element('h4', '', '对话诊断'), element('p', '', report.headline || '每日诊断'))
  for (const row of report.findings || []) {
    if (typeof row === 'string') box.append(element('p', '', row))
    else if (row && typeof row === 'object') {
      const finding = element('p')
      finding.append(element('strong', '', row.title || row.category || '观察'))
      if (typeof row.evidence === 'string') finding.append(document.createTextNode(' ' + row.evidence))
      box.append(finding)
    }
  }
  for (const row of report.cases || report.case_reviews || []) {
    if (typeof row !== 'object' || !row) continue
    const example = element('details')
    const conclusion = row.observation || row.title || row.summary || '对话案例'
    example.append(element('summary', '', conclusion))
    if (row.evidence?.text) example.append(element('blockquote', '', row.evidence.text))
    if (row.suggestion) example.append(element('p', '', row.suggestion))
    box.append(example)
  }
  const suggestions = report.suggestions || report.suggested_config_changes || report.safe_guidance || []
  if (suggestions.length) {
    box.append(element('h4', '', '改进建议'))
    for (const [index, row] of suggestions.entries()) {
      const line = element('div', 'diagnostic-suggestion')
      line.append(element('span', '', typeof row === 'string' ? row : row.instruction || row.reason || '查看原复盘'))
      if (report.suggestions) {
        const status = choice({'待处理': '待处理', '已采纳': '已采纳', '已忽略': '已忽略'},
          report.suggestion_status?.[index] || '待处理')
        status.setAttribute('aria-label', '建议处理状态')
        const feedback = element('small', 'muted')
        status.onchange = async () => {
          status.disabled = true
          feedback.textContent = ''
          try {
            const result = await update({action: 'diagnostic', date: report.date, index, status: status.value})
            if (result) report.suggestion_status = result.diagnostic.suggestion_status
          } catch (error) {
            status.value = report.suggestion_status?.[index] || '待处理'
            feedback.textContent = error.message
          } finally { status.disabled = false }
        }
        line.append(status, feedback)
      }
      box.append(line)
    }
  }
  return box
}

export function mealBoard(meals) {
  const box = element('section', 'private-board')
  box.append(element('h3', '', '饮食档案'))
  if (!meals.length) {
    box.append(element('p', 'empty', '暂无饮食记录。'))
    return box
  }
  const table = element('table', 'list-table')
  const heading = table.createTHead().insertRow()
  for (const title of ['时间（北京）', '用餐', '来源']) heading.append(element('th', '', title))
  const body = table.createTBody()
  for (const row of [...meals].reverse()) {
    const tr = body.insertRow()
    for (const text of [stamp(row.at) || '—', row.title, row.source]) tr.insertCell().textContent = text
  }
  box.append(table)
  return box
}
