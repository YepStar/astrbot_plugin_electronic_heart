import {button, dataOf, element, field} from './ui.js'
import {diagnosticBlock, mealBoard, memoBoard} from './private-records.js'

const cover = new URL('./diary-cover.jpg', import.meta.url).href

function image(style = '') {
  const artwork = element('img', style)
  artwork.src = cover
  artwork.alt = ''
  return artwork
}

function passwordInput(mode) {
  const input = element('input')
  input.type = 'password'
  input.minLength = 6
  input.maxLength = 80
  input.required = true
  input.autocomplete = mode
  return input
}

function monthLabel(month) {
  const [year, number] = month.split('-')
  return `${year}年${Number(number)}月`
}

export function createDiary(root, bridge) {
  let scope = ''
  let state
  let configured = false
  let entries = null
  let notes = []
  let meals = []
  let token = ''
  let section = 'diary'
  let request = 0
  let timer
  let locked = true

  function lock() {
    request++
    clearTimeout(timer)
    const previousToken = token
    token = ''
    entries = null
    meals = []
    notes = []
    section = 'diary'
    if (previousToken && state?.persona) {
      bridge.apiPost('page/records', {action: 'lock', token: previousToken, persona: state.persona}).catch(() => {})
    }
    locked = true
    render()
  }

  function update(data) {
    const next = JSON.stringify([data.persona, data.settings.scope.owner_umo])
    const changed = next !== scope || (!configured && data.diary_vault.configured)
    state = data
    scope = next
    configured = configured && !changed || data.diary_vault.configured
    if (changed || !root.children.length) lock()
    else if (locked) {
      const count = root.querySelector('[data-diary-count]')
      if (count) count.textContent = `${state.diary_vault.count} 条记录`
    }
  }

  async function modify(payload) {
    const activeToken = token
    const result = dataOf(await bridge.apiPost('page/records', {...payload, persona: state.persona, token}))
    if (token !== activeToken || locked) return null
    if (result.memo_notes) notes = result.memo_notes
    return result
  }

  function displayEntry(reader, row) {
    reader.replaceChildren()
    reader.hidden = false
    const heading = element('div', 'card-head')
    const back = button('返回书架')
    back.onclick = () => { reader.replaceChildren(); reader.hidden = true }
    heading.append(element('h3', '', row.date), back)
    reader.append(image('diary-reading-cover'), heading)
    for (const [label, value] of [['日记', row.diary], ['梦境', row.dream?.dream],
      ['梦境余韵', row.dream?.afterglow], ['生活剧情计划', row.story?.outline], ['复盘', row.review]]) {
      if (value) reader.append(element('h4', '', label), element('p', 'record-body', value))
    }
    for (const [label, key] of [['梦境意象', 'imagery'], ['跨天线索', 'threads'], ['未完事项', 'open_items']]) {
      const quotes = row.derivatives?.[key]
      if (quotes?.length) reader.append(element('h4', '', label), element('p', 'record-body', quotes.join('／')))
    }
    if (row.diagnostic) reader.append(diagnosticBlock(row.diagnostic, modify))
    reader.focus({preventScroll: true})
    reader.scrollIntoView({block: 'nearest', behavior: 'smooth'})
  }

  function renderBooks() {
    const header = element('div', 'card-head')
    const info = element('div')
    info.append(element('h2', '', '私密记录'), element('p', 'muted', '已解锁 · 离开此页时自动上锁'))
    const controls = element('div', 'diary-controls')
    const close = button('上锁')
    close.onclick = lock
    const change = button('更改密码')
    const changePanel = element('div', 'diary-change')
    changePanel.hidden = true
    change.onclick = () => { changePanel.hidden = !changePanel.hidden }
    changePanel.append(credentialForm('change'))
    controls.append(change, close)
    header.append(info, controls)

    const pages = element('nav', 'record-controls')
    pages.setAttribute('aria-label', '私密记录分类')
    for (const [key, label] of [['diary', '日记与复盘'], ['memos', '备忘便签'], ['meals', '饮食档案']]) {
      const tab = button(label, key === section ? 'primary' : '')
      tab.setAttribute('aria-pressed', String(key === section))
      tab.onclick = () => { section = key; render() }
      pages.append(tab)
    }
    root.append(header, changePanel, pages)
    if (section === 'memos') { root.append(memoBoard(notes, modify)); return }
    if (section === 'meals') { root.append(mealBoard(meals)); return }
    const months = [...new Set(entries.map(row => row.date.slice(0, 7)))]
    const filter = element('select')
    filter.add(new Option('全部月份', ''))
    for (const month of months) filter.add(new Option(monthLabel(month), month))
    const shelf = element('div', 'diary-shelf')
    const reader = element('article', 'diary-reader')
    reader.tabIndex = -1
    reader.hidden = true
    const showBooks = () => {
      reader.replaceChildren()
      reader.hidden = true
      const filtered = filter.value ? entries.filter(row => row.date.startsWith(filter.value)) : entries
      shelf.replaceChildren(...(filtered.length ? filtered.map(row => {
        const book = button('', 'diary-book')
        const copy = element('span', 'diary-book-label')
        const role = [row.diary && '日记', row.dream && '梦境', row.story && '剧情', (row.review || row.diagnostic) && '复盘'].filter(Boolean).join(' · ')
        copy.append(element('strong', '', row.date), element('small', 'muted', role))
        book.append(image(), copy)
        book.setAttribute('aria-label', `打开 ${row.date} ${role}`)
        book.onclick = () => displayEntry(reader, row)
        return book
      }) : [element('p', 'empty', '暂无日记和复盘。')]))
    }
    filter.onchange = showBooks
    showBooks()
    if (months.length) root.append(field('按月份查看', filter))
    root.append(shelf, reader)
  }

  function credentialForm(mode) {
    const create = mode === 'create'
    const change = mode === 'change'
    const form = element('form', 'diary-form')
    const password = passwordInput(create ? 'new-password' : 'current-password')
    const replacement = change ? passwordInput('new-password') : null
    const confirm = create || change ? passwordInput('new-password') : null
    form.append(field(create ? '设置日记密码' : change ? '当前密码' : '日记密码', password))
    if (replacement) form.append(field('新日记密码', replacement))
    if (confirm) form.append(field('再次输入密码', confirm))
    const feedback = element('p', 'diary-feedback')
    feedback.setAttribute('role', 'status')
    const unlock = element('button', 'primary', create ? '设置密码并打开' : change ? '保存新密码' : '解锁日记')
    unlock.type = 'submit'
    unlock.disabled = !state.settings.scope.owner_umo
    form.append(unlock, feedback)
    form.onsubmit = async event => {
      event.preventDefault()
      if (confirm && confirm.value !== (replacement || password).value) {
        feedback.textContent = '两次输入的密码不一致。'
        confirm.focus()
        return
      }
      const payload = {persona: state.persona, password: password.value, create}
      if (replacement) payload.replacement = replacement.value
      form.reset()
      feedback.textContent = ''
      unlock.disabled = true
      const id = ++request
      try {
        const result = dataOf(await bridge.apiPost('page/diary', payload))
        if (id !== request) return
        configured = true
        clearTimeout(timer)
        if (change) {
          lock()
          root.querySelector('.diary-feedback').textContent = '密码已更新，请重新解锁。'
        } else {
          entries = result.entries
          notes = result.memo_notes || []
          meals = result.meals || []
          token = result.token
          locked = false
          render()
          timer = setTimeout(lock, 10 * 60 * 1000)
        }
      } catch (error) {
        if (id === request) feedback.textContent = error.message || '无法打开日记。'
      } finally {
        if (id === request) unlock.disabled = false
      }
    }
    return form
  }

  function render() {
    root.replaceChildren()
    if (!state?.persona) return
    if (!locked) {
      renderBooks()
      return
    }
    const lockedCard = element('div', 'diary-locked')
    const copy = element('div', 'diary-locked-content')
    const heading = element('div', 'card-head')
    heading.append(element('h2', '', '私密记录'), element('span', 'diary-lock-mark', '已锁定'))
    const count = element('p', 'muted', `${state.diary_vault.count} 条记录`)
    count.dataset.diaryCount = ''
    copy.append(heading, count)
    if (state.settings.scope.owner_umo) {
      if (!configured) copy.append(element('p', 'muted', '首次打开请设置专用密码，至少 6 个字符。'))
      copy.append(credentialForm(configured ? 'open' : 'create'))
    } else copy.append(element('p', 'muted', '绑定此人格的主要私聊后可设置日记密码。'))
    lockedCard.append(image('diary-lock-cover'), copy)
    root.append(lockedCard)
  }

  return {update, lock}
}
