import {button, dataOf, element, field} from './ui.js'

const collectionNames = {items: '单品', outfits: '套装', references: '参考图'}
const storageKeys = {items: 'wardrobe_items', outfits: 'wardrobe_outfits', references: 'reference_catalog'}
const slots = {upper: '上装', lower: '下装', whole: '连身', feet: '鞋袜', extra: '配饰'}
const outfitCategories = {daily_outfit: '日常', formalwear: '正式', homewear: '居家', sleepwear: '睡衣', swimwear: '泳装', cosplay: '角色造型'}
const owners = {owned: '自有', reference: '仅作参考'}
const roles = {identity: '身份', outfit: '服装', scene: '场景'}
const category = (collection, row) => collection === 'items' ? slots[row.slot] || '其他'
  : collection === 'outfits' ? owners[row.ownership] || '自有' : outfitCategories[row.outfit_category] || '其他'
const detail = (collection, row) => (collection === 'items' ? row.description : collection === 'outfits' ? row.style : row.note) || ''
const title = (collection, row) => row.name || (collection === 'references' ? `${category(collection, row)}参考图` : '未命名')
const memberId = member => typeof member === 'string' ? member : member?.item_id || member?.id
const readRows = value => JSON.parse(value || '[]')
const labelList = values => values.filter(Boolean).map(value => element('span', 'tag', value))

function control(type, value = '', limit) {
  const input = element(type === 'text' ? 'input' : type)
  if (limit) input.maxLength = limit
  input.value = value
  return input
}

function selectOf(values, value) {
  const input = element('select')
  for (const [key, name] of Object.entries(values)) input.add(new Option(name, key))
  if (value && !(value in values)) input.add(new Option(value, value))
  if (value) input.value = value
  return input
}

function editorDialog(heading, body, commit, remove) {
  const dialog = element('dialog', 'wardrobe-dialog')
  const top = element('div', 'card-head')
  const close = button('关闭')
  top.append(element('h2', '', heading), close)
  const form = element('form', 'wardrobe-form')
  const feedback = element('p', 'wardrobe-dialog-feedback')
  feedback.setAttribute('role', 'status')
  const actions = element('div', 'dialog-actions')
  const save = element('button', 'primary', '应用到草稿')
  save.type = 'submit'
  if (remove) {
    const removeButton = button('移出衣柜', 'danger-text')
    removeButton.addEventListener('click', () => {
      const message = remove()
      if (message) feedback.textContent = message
      else dialog.close()
    })
    actions.append(removeButton)
  }
  actions.append(save)
  form.append(body, feedback, actions)
  dialog.append(top, form)
  document.body.append(dialog)
  close.onclick = () => dialog.close()
  dialog.addEventListener('close', () => dialog.remove(), {once: true})
  form.onsubmit = event => {
    event.preventDefault()
    const message = commit()
    if (message) feedback.textContent = message
    else dialog.close()
  }
  dialog.showModal()
}

export function createWardrobe({persona, settings, bridge, onChange, view}) {
  const groups = Object.fromEntries(Object.entries(storageKeys).map(([group, key]) => [group, readRows(settings[key])]))
  const mappedAssets = JSON.parse(settings.wardrobe_asset_map || '{}')
  const container = element('div', 'wardrobe-workspace')
  const tools = element('div', 'wardrobe-tools')
  const modes = element('div', 'wardrobe-modes')
  modes.setAttribute('role', 'group')
  modes.setAttribute('aria-label', '衣柜分类')
  const search = control('text')
  search.type = 'search'
  search.value = view.search || ''
  search.placeholder = '搜索名称、描述或标签'
  search.setAttribute('aria-label', '搜索衣柜')
  const filter = element('select')
  filter.setAttribute('aria-label', '筛选衣柜类别')
  const count = element('span', 'muted')
  const add = button('添加单品')
  const grid = element('div', 'wardrobe-grid')
  let collection = view.collection || 'items'
  const buttons = new Map()
  const cache = new Map()
  for (const [name, label] of Object.entries(collectionNames)) {
    const item = button(label)
    item.onclick = () => {
      collection = view.collection = name
      search.value = view.search = ''
      view.filter = ''
      render()
    }
    modes.append(item)
    buttons.set(name, item)
  }
  tools.append(modes, search, filter, count, add)
  container.append(tools, grid)

  function commit() {
    for (const [key, group] of Object.entries(groups)) settings[storageKeys[key]] = JSON.stringify(group)
    onChange()
    render()
  }

  function loadAsset(group, row, index = 0, large = false) {
    const key = JSON.stringify([group, row.id, index, large])
    if (!cache.has(key)) {
      const pending = bridge.apiPost('page/wardrobe-image', {persona, collection: group, id: row.id, index, large})
        .then(dataOf).catch(() => {
          cache.delete(key)
          return {image: null, total: 0}
        })
      cache.set(key, pending)
    }
    return cache.get(key)
  }

  const observer = new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue
      observer.unobserve(entry.target)
      entry.target.loadPreview()
    }
  }, {rootMargin: '120px'})

  function itemAssets(row) {
    return Array.isArray(row?.asset_ids) && row.asset_ids.some(key => Object.hasOwn(mappedAssets, key))
  }

  function hasPreview(group, row) {
    if (group === 'references') return Boolean(row.source)
    return itemAssets(row) || (group === 'outfits' && (row.items || []).some(member =>
      itemAssets(groups.items.find(item => item.id === memberId(member)))))
  }

  function preview(group, row) {
    const modal = element('dialog', 'wardrobe-dialog media-dialog')
    const heading = element('div', 'card-head')
    const close = button('关闭')
    heading.append(element('h2', '', title(group, row)), close)
    const stage = element('div', 'wardrobe-large')
    const commands = element('div', 'wardrobe-preview-actions')
    const previous = button('上一张')
    const next = button('下一张')
    const page = element('span', 'muted')
    page.setAttribute('role', 'status')
    commands.append(previous, page, next)
    modal.append(heading, stage, commands)
    document.body.append(modal)
    modal.addEventListener('close', () => modal.remove(), {once: true})
    close.onclick = () => modal.close()
    let offset = 0
    async function load() {
      previous.disabled = true
      next.disabled = true
      stage.replaceChildren(element('span', 'muted', '正在读取图片…'))
      const {image, total} = await loadAsset(group, row, offset, true)
      if (!modal.open) return
      if (image) {
        const photo = element('img')
        photo.alt = title(group, row)
        photo.src = image
        stage.replaceChildren(photo)
      } else stage.replaceChildren(element('span', 'muted', '图片暂不可用'))
      page.textContent = total ? `${offset + 1} / ${total}` : ''
      previous.disabled = offset === 0
      next.disabled = offset + 1 >= total
    }
    previous.onclick = () => { offset--; void load() }
    next.onclick = () => { offset++; void load() }
    modal.showModal()
    void load()
  }

  function edit(group, row) {
    const current = row ?? {id: `wardrobe-${Array.from(crypto.getRandomValues(new Uint32Array(2)), value => value.toString(36)).join('-')}`}
    const content = element('div', 'fields')
    const name = control('text', current.name || '', 80)
    name.required = true
    const notes = control('textarea', detail(group, current), 1200)
    if (group !== 'references') content.append(field('名称', name))
    content.append(field(group === 'outfits' ? '风格描述' : group === 'items' ? '款式与材质' : '参考图说明', notes))
    const ownership = selectOf(owners, current.ownership || 'owned')
    let commitRow
    if (group === 'items') {
      const slot = selectOf(slots, current.slot || 'upper')
      const tags = control('text', (current.tags || []).join('、'), 240)
      const grouping = element('div', 'wardrobe-form-pair')
      grouping.append(field('部位', slot), field('归属', ownership))
      content.append(grouping, field('标签（用顿号分隔）', tags))
      commitRow = () => ({...current, name: name.value.trim(), description: notes.value.trim(),
        slot: slot.value, ownership: ownership.value, tags: tags.value.split(/[、,，]/).map(tag => tag.trim()).filter(Boolean),
        precision: current.precision || 'loose', asset_ids: current.asset_ids || []})
    } else if (group === 'outfits') {
      const selected = new Map((current.items || []).map(member => [memberId(member), member]))
      const members = element('fieldset', 'subgroup outfit-members')
      members.append(element('legend', '', '搭配中的单品'))
      const choices = element('div', 'choices')
      for (const item of groups.items) {
        const checkbox = element('input')
        checkbox.type = 'checkbox'
        checkbox.checked = selected.has(item.id)
        checkbox.onchange = () => {
          if (checkbox.checked) selected.set(item.id, item.id)
          else selected.delete(item.id)
        }
        const label = element('label')
        label.append(checkbox, element('span', '', item.name || '未命名单品'))
        choices.append(label)
      }
      members.append(choices)
      content.append(field('归属', ownership), members)
      commitRow = () => ({...current, name: name.value.trim(), style: notes.value.trim(), ownership: ownership.value,
        kind: selected.size ? 'bundle' : 'style', items: [...selected.values()],
        precision: current.precision || 'loose', asset_ids: current.asset_ids || []})
    } else {
      const type = selectOf(outfitCategories, current.outfit_category)
      if (!current.outfit_category) type.add(new Option('未分类', '', true, true), 0)
      const source = control('text', current.source || '', 300)
      source.required = true
      source.placeholder = '例如 reference_assets/服装参考.jpg'
      const selectedRoles = new Set(current.reference_roles || ['outfit'])
      const roleChoices = element('fieldset', 'subgroup')
      const group = element('div', 'choices')
      for (const [role, name] of Object.entries(roles)) {
        const input = element('input')
        input.type = 'checkbox'
        input.checked = selectedRoles.has(role)
        input.onchange = () => { if (input.checked) selectedRoles.add(role); else selectedRoles.delete(role) }
        const label = element('label')
        label.append(input, element('span', '', name))
        group.append(label)
      }
      roleChoices.append(element('legend', '', '参考用途'), group)
      content.append(field('服装类别', type), field('图片路径（相对于插件数据目录）', source), roleChoices)
      commitRow = () => ({...current, kind: current.kind || 'library', note: notes.value.trim(), source: source.value.trim(),
        outfit_category: type.value, reference_roles: [...selectedRoles]})
    }
    editorDialog(row ? `编辑${collectionNames[group]}` : `添加${collectionNames[group]}`, content, () => {
      const updated = commitRow()
      if (group !== 'references' && !updated.name) return '请输入名称。'
      if (group === 'references' && !updated.source) return '请输入图片路径。'
      if (row) groups[group][groups[group].indexOf(row)] = updated
      else groups[group].push(updated)
      commit()
      return ''
    }, row && (() => {
      if (group === 'items' && groups.outfits.some(outfit => (outfit.items || []).some(member => memberId(member) === row.id))) {
        return '此单品仍在套装中使用，请先从相关套装移除。'
      }
      groups[group] = groups[group].filter(item => item !== row)
      commit()
      return ''
    }))
  }

  function render() {
    observer.disconnect()
    const rows = groups[collection]
    const available = [...new Set(rows.map(row => category(collection, row)))].sort((a, b) => a.localeCompare(b, 'zh-CN'))
    const selected = view.filter
    filter.replaceChildren(new Option('全部类别', ''), ...available.map(value => new Option(value, value)))
    filter.value = available.includes(selected) ? selected : ''
    for (const [name, control] of buttons) {
      control.setAttribute('aria-pressed', String(name === collection))
      control.textContent = `${collectionNames[name]} ${groups[name].length}`
    }
    add.disabled = rows.length >= 180
    add.textContent = `添加${collectionNames[collection]}`
    add.onclick = () => edit(collection)
    const needle = search.value.trim().toLocaleLowerCase()
    const filtered = rows.filter(row => (!filter.value || category(collection, row) === filter.value)
      && (!needle || [title(collection, row), detail(collection, row), category(collection, row), ...(row.tags || [])].join(' ').toLocaleLowerCase().includes(needle)))
    count.textContent = filtered.length < rows.length ? `${filtered.length} / ${rows.length} 项` : `${rows.length} 项`
    const group = collection
    const cards = filtered.map(row => {
      const card = element('article', 'wardrobe-card')
      const picture = element('div', 'wardrobe-thumb')
      if (hasPreview(group, row)) {
        const open = button('', 'wardrobe-photo')
        open.setAttribute('aria-label', `查看：${title(group, row)}`)
        open.append(element('span', 'muted', '加载图片'))
        open.onclick = () => preview(group, row)
        picture.append(open)
        picture.loadPreview = async () => {
          const {image} = await loadAsset(group, row)
          if (!picture.isConnected) return
          if (!image) {
            open.textContent = '图片暂不可用'
            return
          }
          const photo = element('img')
          photo.alt = ''
          photo.src = image
          open.replaceChildren(photo)
        }
        observer.observe(picture)
      } else picture.append(element('span', 'muted', '暂无图片'))
      const body = element('div', 'wardrobe-card-body')
      const heading = element('h3', '', title(group, row))
      const flags = element('div', 'wardrobe-tags')
      const rolesOrTags = group === 'references' ? (row.reference_roles || []).map(role => roles[role] || role)
        : group === 'items' ? [owners[row.ownership] || owners.owned, ...(row.tags || []).slice(0, 3)] : []
      flags.append(...labelList([category(group, row), ...rolesOrTags]))
      const description = element('p', 'muted wardrobe-description', detail(group, row) || '暂无说明')
      if (detail(group, row)) description.title = detail(group, row)
      body.append(heading, flags, description)
      if (group === 'outfits' && row.items?.length) {
        const names = row.items.map(member => groups.items.find(item => item.id === memberId(member))?.name).filter(Boolean)
        if (names.length) body.append(element('p', 'wardrobe-members', names.join(' · ')))
      }
      const actions = element('div', 'wardrobe-card-actions')
      const editButton = button('编辑')
      editButton.setAttribute('aria-label', `编辑：${title(group, row)}`)
      editButton.onclick = () => edit(group, row)
      actions.append(editButton)
      card.append(picture, body, actions)
      return card
    })
    grid.replaceChildren(...(cards.length ? cards : [element('p', 'empty', needle || filter.value ? '没有符合条件的条目。' : '此分类还没有条目。')]))
  }
  search.oninput = () => { view.search = search.value; render() }
  search.onkeydown = event => { if (event.key === 'Enter') event.preventDefault() }
  filter.onchange = () => { view.filter = filter.value; render() }
  render()
  return container
}
