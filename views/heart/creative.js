import {button, dataOf, element, field} from './ui.js'

const labels = {
  drafting: '创作中', finished: '已完成', paused: '已暂停',
}

export function createCreative(root, bridge, onSettingsSaved) {
  let scope = ''
  let requestId = 0
  let library
  let selected
  let cover
  let settings
  let dirty = false
  let busy = false
  let visible = false
  let notice = ''
  let failed = false
  let idea = ''
  let shelf = 'all'

  async function getCover(id) {
    if (!selected?.has_cover) return
    const result = await bridge.apiPost('page/creative', {persona: scope, action: 'image', value: selected.id})
    if (id === requestId && result?.status === 'ok') {
      cover = result.data?.image
      render()
    }
  }

  async function request(action, value = '', extra = {}) {
    if (!scope || busy) return
    const id = ++requestId
    busy = true
    notice = ''
    failed = false
    render()
    try {
      const response = dataOf(await bridge.apiPost('page/creative', {persona: scope, action, value, ...extra}))
      if (id !== requestId) return
      library = response
      selected = response.selected || null
      cover = null
      if (!dirty || action === 'settings') settings = structuredClone(response.settings)
      if (action === 'settings') {
        dirty = false
        onSettingsSaved?.(scope, response.settings)
        notice = '创作配置已保存。'
      }
      if (action === 'create' && selected) {
        idea = ''
        notice = '作品已建立。'
      }
      if (action === 'advance') notice = '续写已保存。'
      if (action === 'edit') notice = '修改已保存。'
      if (action === 'rebuild') notice = '创作记忆已重建。'
      if (action === 'cover') notice = selected?.cover_error || '封面已更新。'
    } catch (reason) {
      if (id === requestId) {
        notice = reason.message || '创作操作失败'
        failed = true
      }
    } finally {
      if (id === requestId) {
        busy = false
        render()
        void getCover(id).catch(() => {})
      }
    }
  }

  function settingsPanel() {
    const card = element('section', 'card creative-settings')
    const form = element('form')
    const config = element('div', 'creative-config-grid')
    const saved = element('small', 'muted', dirty ? '有未保存的创作设置' : '')
    const save = element('button', 'primary', '保存创作设置')
    save.type = 'submit'
    save.disabled = !dirty || busy
    function update(key, value) {
      settings[key] = value
      dirty = true
      save.disabled = false
      saved.textContent = '有未保存的创作设置'
    }
    function toggle(key, title) {
      const control = element('input')
      control.type = 'checkbox'
      control.checked = settings[key]
      control.disabled = busy
      control.onchange = () => update(key, control.checked)
      return field(title, control)
    }
    function slider(key, title) {
      const wrapper = element('div', 'creative-range')
      const input = element('input')
      input.type = 'range'
      input.min = 0
      input.max = 100
      input.value = settings[key]
      input.disabled = busy
      const output = element('output', '', `${settings[key]}%`)
      input.oninput = () => {
        update(key, input.valueAsNumber)
        output.textContent = `${input.value}%`
      }
      wrapper.append(field(title, input), output)
      return wrapper
    }
    function number(key, title, low, high) {
      const input = element('input')
      input.type = 'number'
      input.min = low
      input.max = high
      input.required = true
      input.value = settings[key]
      input.disabled = busy
      input.oninput = () => update(key, input.valueAsNumber)
      return field(title, input)
    }
    function words(key, title, multiline = false) {
      const input = element(multiline ? 'textarea' : 'input')
      if (multiline) input.rows = 2
      input.value = settings[key]
      input.disabled = busy
      input.maxLength = multiline ? 2000 : 80
      input.oninput = () => update(key, input.value)
      return field(title, input)
    }
    function model(key, title) {
      const select = element('select')
      select.add(new Option(key === 'provider' ? '跟随绑定会话' : '跟随创作模型', ''))
      for (const id of new Set([...library.providers, settings[key]].filter(Boolean))) select.add(new Option(id, id))
      select.value = settings[key]
      select.disabled = busy
      select.onchange = () => update(key, select.value)
      return field(title, select)
    }
    config.append(toggle('enabled', '启用创作'), toggle('auto_cover', '自动生成封面'),
      slider('inspiration_percent', '自动灵感'), slider('share_percent', '自动分享'),
      number('active_limit', '同时创作上限', 1, 10), number('session_chars', '每轮目标字数', 120, 1200),
      number('idle_minutes', '自动创作前空闲分钟', 10, 360), words('style', '创作风格'),
      model('provider', '创作模型'), model('outline_provider', '大纲模型'), model('review_provider', '审校模型'))
    form.append(config, words('direction', '创作方向', true), save, saved)
    form.onsubmit = event => { event.preventDefault(); void request('settings', selected?.id || '', {settings}) }
    card.append(element('h2', '', '创作配置'), form)
    return card
  }

  function projectCard(row, book = false) {
    const item = button('', book ? 'creative-book shelf-book' : 'creative-book')
    item.disabled = busy
    item.setAttribute('aria-pressed', String(selected?.id === row.id))
    const progress = element('progress')
    progress.max = row.target_chars || 1
    progress.value = row.current_chars || 0
    progress.setAttribute('aria-label', '作品进度')
    const title = element('strong', '', row.title || '未命名作品')
    if (book) {
      const spine = element('div', 'creative-book-cover')
      spine.append(element('small', '', row.work_type || '作品'), title)
      item.append(spine)
    } else item.append(title)
    item.append(element('span', 'muted', [labels[row.status] || row.status, row.work_type].filter(Boolean).join(' · ')),
      progress, element('small', 'muted', `${row.current_chars || 0} / ${row.target_chars || 0} 字`))
    item.onclick = () => request('read', row.id)
    return item
  }

  function reader() {
    const panel = element('article', 'card creative-reader')
    const top = element('div', 'card-head')
    top.append(element('h2', '', selected.title || '未命名作品'))
    const buttons = element('div', 'record-controls')
    if (selected.status === 'drafting') {
      const advance = button('续写', 'primary')
      advance.disabled = busy || !library.settings.enabled
      advance.onclick = () => request('advance', selected.id)
      buttons.append(advance)
    }
    for (const [title, action] of [['重建创作记忆', 'rebuild'], ['生成封面', 'cover']]) {
      const control = button(title)
      control.disabled = busy || !library.settings.enabled
      control.onclick = () => request(action, selected.id)
      buttons.append(control)
    }
    top.append(buttons)
    panel.append(top)
    if (cover) {
      const artwork = element('img', 'creative-artwork')
      artwork.src = cover
      artwork.alt = `《${selected.title}》封面`
      panel.append(artwork)
    }
    if (selected.premise) panel.append(element('p', 'muted', selected.premise))
    if (selected.next_hint) panel.append(element('p', 'muted', `下一步 · ${selected.next_hint}`))
    if (selected.outline?.length) {
      const outline = element('details')
      const list = element('ol')
      list.append(...selected.outline.map(value => element('li', '', value)))
      outline.append(element('summary', '', '大纲'), list)
      panel.append(outline)
    }
    if (selected.chapters?.length) {
      for (const [index, row] of selected.chapters.entries()) {
        const chapter = element('section', 'creative-chapter')
        chapter.append(element('h3', '', `片段 ${index + 1}`), element('div', 'record-body', row.text))
        panel.append(chapter)
      }
    } else panel.append(element('p', 'empty', '正文尚未写入。'))
    const edit = element('details')
    edit.append(element('summary', '', '编辑作品'))
    const form = element('form', 'creative-form')
    const part = element('select')
    const edits = [['标题', 'title', selected.title], ['简介', 'premise', selected.premise],
      ['大纲', 'outline', selected.outline?.join('\n')], ['下一步', 'next_hint', selected.next_hint],
      ...(selected.chapters || []).map((row, index) => [`片段 ${index + 1}`, `chapter:${index}`, row.text])]
    edits.forEach(([title, key]) => part.add(new Option(title, key)))
    const input = element('textarea')
    input.rows = 4
    input.maxLength = 5000
    input.required = true
    const display = () => { input.value = edits.find(row => row[1] === part.value)?.[2] || '' }
    part.onchange = display
    display()
    const save = element('button', '', '保存修改')
    save.type = 'submit'
    save.disabled = busy || !library.settings.enabled
    form.append(field('修改位置', part), field('内容', input), save)
    form.onsubmit = event => {
      event.preventDefault()
      const chapter = part.value.startsWith('chapter:')
      void request('edit', selected.id, {field: chapter ? 'chunk_text' : part.value,
        chapter: chapter ? Number(part.value.split(':')[1]) : -1, text: input.value})
    }
    edit.append(form)
    panel.append(edit)
    return panel
  }

  function render() {
    if (!visible) return
    const work = element('section', 'card')
    const header = element('div', 'card-head')
    header.append(element('h2', '', '进行中的作品'))
    const refresh = button('刷新')
    refresh.disabled = busy
    refresh.onclick = () => request(selected ? 'read' : 'list', selected?.id)
    header.append(refresh)
    work.append(header)
    const status = element('p', failed ? 'error' : 'muted', notice || (busy ? '正在处理创作请求…' : ''))
    status.setAttribute('role', 'status')
    work.append(status)
    if (!library?.projects || !settings) {
      root.replaceChildren(work)
      return
    }
    const start = element('form', 'creative-form')
    const prompt = element('textarea')
    prompt.rows = 2
    prompt.maxLength = 220
    prompt.required = true
    prompt.value = idea
    prompt.disabled = busy
    prompt.oninput = () => { idea = prompt.value }
    const create = element('button', 'primary', '建立作品')
    create.type = 'submit'
    create.disabled = busy || !library.bound || !library.settings.enabled
    start.append(field('创作灵感', prompt), create)
    start.onsubmit = event => { event.preventDefault(); if (idea.trim()) void request('create', idea.trim()) }
    if (!library.bound) work.append(element('p', 'muted', '保存主要私聊绑定后可开始创作。'))
    work.append(start)
    const open = element('div', 'creative-library')
    open.append(...library.projects.filter(row => row.status === 'drafting').map(row => projectCard(row)))
    work.append(open.children.length ? open : element('p', 'empty', '还没有进行中的作品。'))

    const bookcase = element('section', 'card creative-bookcase')
    const tools = element('div', 'card-head')
    tools.append(element('h2', '', `书架 · ${library.projects.length} 部`))
    const filter = element('select')
    filter.setAttribute('aria-label', '筛选书架')
    filter.add(new Option('全部作品', 'all'))
    filter.add(new Option('已完成', 'finished'))
    filter.add(new Option('创作中', 'drafting'))
    filter.value = shelf
    filter.onchange = () => { shelf = filter.value; render() }
    tools.append(filter)
    const books = element('div', 'creative-library')
    books.append(...library.projects.filter(row => shelf === 'all' || row.status === shelf).map(row => projectCard(row, true)))
    bookcase.append(tools, books.children.length ? books : element('p', 'empty', '当前没有可展示的作品。'))
    root.replaceChildren(settingsPanel(), work, bookcase)
    if (selected) root.append(reader())
  }

  return {
    open(persona) {
      if (visible && scope === persona) return
      requestId++
      visible = true
      scope = persona || ''
      library = selected = cover = settings = null
      dirty = busy = failed = false
      notice = idea = ''
      shelf = 'all'
      render()
      void request('list')
    },
    close() {
      visible = false
      requestId++
      busy = false
      library = selected = cover = settings = null
      root.replaceChildren()
    },
  }
}
