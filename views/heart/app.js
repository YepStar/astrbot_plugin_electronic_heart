import {createCreative} from './creative.js'
import {createCompanionReview} from './companion-review.js'
import {createDiary} from './diary.js'
import {button, dataOf, element} from './ui.js'
import {renderStatistics} from './statistics.js'
import {createWardrobe} from './wardrobe.js'

const get = id => document.getElementById(id)
const bridge = window.AstrBotPluginView || window.AstrBotPluginPage
const diary = createDiary(get('records'), bridge)
const companionReview = createCompanionReview(get('agreements'), get('style-review'), (payload, message, beforeRender) =>
  action(() => bridge.apiPost('page/review', payload), {message, beforeRender}))
const creative = createCreative(get('pane-creative'), bridge, (persona, settings) => {
  if (state?.persona === persona) state.settings.creative = settings
  if (drafts.has(persona)) drafts.get(persona).creative = structuredClone(settings)
})
const labels = {
  attachment: '依恋', curiosity: '好奇', reflection: '反刍', duty: '责任',
  social: '社交', fatigue: '疲惫', intimacy: '亲密', stress: '压力', joy: '喜悦',
  expectation: '期待', blame: '责怪', doubt: '怀疑',
}
const agendaLabels = {planned: '待执行', in_progress: '进行中', completed: '已完成', partial: '部分完成', unconfirmed: '暂无完成回执', simulating: '虚拟进行中', simulated: '虚拟已完成'}
const outcomeLabels = {completed: '有实际浏览记录', empty: '未浏览到有效内容', interrupted: '中断', failed: '执行失败', running: '进行中'}
const activityKinds = {routine: '日常', rest: '休息', reflection: '独处复盘', browse: '浏览'}
const receiptNames = {reserved: '等待发送', archived: '已发送并归档', delivered: '已发送，待归档', unconfirmed: '送达待确认'}
const tabs = [...document.querySelectorAll('[data-tab]')]
const drafts = new Map()
const dirty = new Set()
const wardrobeViews = new Map()
const formatter = new Intl.DateTimeFormat('zh-CN', {timeZone: 'Asia/Shanghai', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23'})
let state
let editingPersona
let busy = false
let refreshPending = false
let interaction = 0
let currentTab = 'heart'
let currentChapter = 'character'

function stamp(value) {
  if (!value) return '—'
  const date = new Date(typeof value === 'number' ? value * 1000 : value)
  return Number.isNaN(date.getTime()) ? '—' : formatter.format(date)
}

function setText(id, value) {
  get(id).textContent = value
}

function empty(text) {
  return element('p', 'empty', text)
}

function feedback(message = '', error = false) {
  const node = get('feedback')
  node.classList.toggle('error', error)
  node.hidden = !message
  node.textContent = message
}

function scheduleNotice(message = '', error = false) {
  const node = get('schedule-notice')
  node.classList.toggle('error', error)
  node.hidden = !message
  node.textContent = message
}

function statusControls() {
  const id = state?.persona
  get('refresh').disabled = busy
  get('persona').disabled = busy || !state
  get('settings-form').inert = busy
  get('regenerate').disabled = busy || !id || !state.settings.scope.owner_umo || dirty.has(id)
  get('save').disabled = busy || !dirty.has(id)
  get('discard').disabled = busy || !dirty.has(id)
  get('savebar').hidden = !dirty.has(id)
  setText('draft-status', dirty.has(id) ? '有未保存的修改' : '配置已保存')
}

function markDirty() {
  dirty.add(state.persona)
  statusControls()
  if (dirty.has(state.persona)) scheduleNotice('保存当前配置后即可重新生成日程。')
}

function activeTab(key, focus = false) {
  if (currentTab === 'records' && key !== currentTab) diary.lock()
  if (currentTab === 'creative' && key !== currentTab) creative.close()
  currentTab = key
  if (key === 'creative') creative.open(state?.persona)
  if (key === 'statistics' && state) renderStatistics(get('pane-statistics'), state.statistics, state.proactive_panel)
  for (const tab of tabs) {
    const active = tab.dataset.tab === key
    tab.setAttribute('aria-selected', String(active))
    tab.tabIndex = active ? 0 : -1
    get(tab.getAttribute('aria-controls')).hidden = !active
    if (active && focus) tab.focus()
  }
}

for (const tab of tabs) {
  tab.addEventListener('click', () => activeTab(tab.dataset.tab))
  tab.addEventListener('keydown', event => {
    const current = tabs.indexOf(tab)
    const offsets = {ArrowLeft: -1, ArrowRight: 1}
    const index = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1
      : event.key in offsets ? (current + offsets[event.key] + tabs.length) % tabs.length : -1
    if (index < 0) return
    event.preventDefault()
    activeTab(tabs[index].dataset.tab, true)
  })
}
for (const button of document.querySelectorAll('[data-open-tab]')) {
  button.addEventListener('click', () => activeTab(button.dataset.openTab, true))
}

function factList(target, entries) {
  target.replaceChildren(...entries.flatMap(([name, value]) => [element('dt', '', name), element('dd', '', value)]))
}

function fillList(target, rows, placeholder, label) {
  target.replaceChildren(...(rows.length ? rows : [empty(placeholder)]))
  if (label && rows.length) target.prepend(element('h3', 'subheading', label))
}

function updateOverview(data) {
  setText('overview-mood', data.emotion.mood || data.emotion.mode_label || '—')
  setText('overview-mode', [data.emotion.mode_label, data.emotion.updated_at ? stamp(data.emotion.updated_at) : '尚无互动记录'].filter(Boolean).join(' · '))
  setText('overview-stage', data.relationship_stage)
  const activity = data.activity || data.suggested_activity
  setText('overview-activity-label', data.activity ? '正在进行' : '当前日程')
  setText('overview-activity', activity?.title || '等待安排')
  setText('overview-activity-detail', data.activity ? '已有活动回执' : data.suggested_activity ? '计划中' : '当前时段暂无安排')
  setText('overview-status', data.persona ? data.availability : '请选择人格')
  const weather = data.weather
  const context = [
    data.cycle?.phase,
    weather ? `${weather.place} · ${weather.condition} ${weather.temperature}℃` : data.weather_enabled ? '暂未读取到天气' : '',
  ]
  setText('overview-context', context.filter(Boolean).join(' · '))
  document.querySelector('[data-open-tab="conversation"]').disabled = !data.persona
}

function driveBar(key, value, baseline) {
  const bar = element('div', 'drive-track')
  bar.setAttribute('role', 'meter')
  bar.setAttribute('aria-label', labels[key])
  bar.setAttribute('aria-valuemin', '0')
  bar.setAttribute('aria-valuemax', '100')
  bar.setAttribute('aria-valuenow', String(value))
  bar.style.setProperty('--value', `${value}%`)
  bar.style.setProperty('--baseline', `${baseline}%`)
  bar.append(element('span', 'drive-fill'), element('span', 'drive-base'))
  const row = element('li', 'drive')
  row.append(element('span', '', labels[key]), bar, element('output', '', value))
  return row
}

function metricRing(key, value) {
  const unit = element('div', 'metric')
  const ring = element('div', 'metric-ring')
  ring.style.setProperty('--value', `${value}%`)
  ring.append(element('span', '', value))
  unit.append(ring, element('span', '', labels[key]))
  return unit
}

function compactEntry(tag, title, detail) {
  const row = element(tag, 'compact-item')
  row.append(element('strong', '', title))
  if (detail) row.append(element('small', '', detail))
  return row
}

function updateHeart(data) {
  const heart = data.heart_panel
  const drives = Object.entries(data.emotion.drives)
  get('drives').replaceChildren(...drives.map(([key, value]) => driveBar(key, value, heart.baseline[key])))
  setText('heart-updated', data.emotion.updated_at ? `更新于 ${stamp(data.emotion.updated_at)}` : '初始状态')
  get('heart-metrics').replaceChildren(...Object.entries(heart.metrics).map(([key, value]) => metricRing(key, value)))
  const blame = get('blame-context')
  blame.hidden = !(heart.last_blame || heart.next_decay)
  blame.textContent = [heart.last_blame ? `最近责怪 · ${heart.last_blame.reason} · ${stamp(heart.last_blame.at)}` : '',
    heart.next_decay ? `下次自然回落判定 · ${stamp(heart.next_decay)}` : ''].filter(Boolean).join('  /  ')
  const reasons = get('doubt-reasons')
  reasons.hidden = !heart.doubt_reasons.length
  reasons.replaceChildren(...heart.doubt_reasons.map(row => compactEntry('div', row.reason, `${stamp(row.at)} · ${row.delta > 0 ? '+' : ''}${row.delta}`)))
  fillList(get('thoughts'), heart.thoughts.map(row => compactEntry('li', row.text || row.label, [row.hint, `保留至 ${stamp(row.expires)}`].filter(Boolean).join(' · '))), '目前没有待满足的念头。')
  fillList(get('recent-thoughts'), heart.recent_thoughts.map(row => compactEntry('div', row.text, stamp(row.at))), '', '最近完成的念头')

  if (!heart.changes.length) {
    get('changes').replaceChildren(empty('有新的私聊互动后，这里会显示发生了哪些变化。'))
    return
  }
  const table = element('table', 'list-table')
  const headings = table.createTHead().insertRow()
  for (const title of ['原因', '数值变化', '时间']) headings.append(element('th', '', title))
  const rows = table.createTBody()
  for (const event of heart.changes) {
    const row = rows.insertRow()
    row.insertCell().textContent = event.reason
    const deltas = row.insertCell()
    deltas.className = 'changes-delta'
    for (const [key, value] of Object.entries(event.deltas)) {
      deltas.append(element('span', `difference ${value > 0 ? 'up' : 'down'}`, `${labels[key] || key} ${value > 0 ? '+' : ''}${value}`))
    }
    row.insertCell().textContent = stamp(event.at)
  }
  get('changes').replaceChildren(table)
}

function updateSchedule(data) {
  const {today, generated_at: generated} = data
  setText('schedule-subtitle', `${today} · 北京时间${generated ? ` · 更新于 ${stamp(generated)}` : ''}`)
  if (!data.settings.scope.owner_umo && !dirty.has(data.persona)) scheduleNotice('先在「私聊与表达」中保存绑定私聊，即可生成日程。')
  const paired = [
    ['当前候选', data.suggested_activity?.title || '暂无'],
    ['实际活动', data.activity?.title || '暂无已开始的活动'],
  ]
  const conversation = data.conversation_activities || []
  const receiptList = get('conversation-activity-list')
  receiptList.hidden = !conversation.length
  const entries = conversation.map(row => element('li', '', row.title))
  const listOfReceipts = element('ul')
  listOfReceipts.append(...entries)
  receiptList.replaceChildren(element('h3', '', '今日私聊活动'), listOfReceipts)
  get('schedule-overview').replaceChildren(...paired.map(([name, value]) => {
    const card = element('div')
    card.append(element('span', '', name), element('strong', '', value))
    return card
  }))
  const list = element('ul', 'timeline')
  for (const slot of data.today_schedule) {
    const selected = slot.current
    const row = element('li', `timeline-row${selected ? ' current' : ''}`)
    const description = element('div')
    const meta = element('div', 'slot-meta')
    const origin = slot.fixed ? '固定事项' : slot.source === 'generated' ? '生成候选' : '手动安排'
    meta.append(element('span', slot.fixed ? 'tag fixed' : 'tag', origin), element('span', '', activityKinds[slot.kind]))
    if (slot.carried) meta.append(element('span', '', '从昨日延续'))
    else if (slot.end < slot.start) meta.append(element('span', '', '延续至次日'))
    if (slot.reconciliation?.status) {
      meta.append(element('span', 'tag', agendaLabels[slot.reconciliation.status]))
    }
    if (selected) meta.append(element('span', 'tag fixed', '当前候选'))
    description.append(element('div', 'slot-title', slot.title), meta)
    if (selected && data.refinement) {
      description.append(element('small', 'muted', [data.refinement.detail, data.refinement.location].filter(Boolean).join(' · ')))
    }
    for (const evidence of slot.reconciliation?.evidence || []) {
      description.append(element('small', 'muted', [evidence.title,
        evidence.observed_count > 0 ? `已浏览 ${evidence.observed_count} 条` : outcomeLabels[evidence.outcome]].filter(Boolean).join(' · ')))
    }
    const virtualEnd = slot.reconciliation?.simulation?.ended_at
    if (virtualEnd) description.append(element('small', 'muted', `虚拟日程回执 · ${stamp(virtualEnd)} 完成`))
    const start = slot.carried ? '00:00' : slot.start
    const end = !slot.carried && slot.end < slot.start ? `次日 ${slot.end}` : slot.end
    row.append(element('div', 'slot-time', `${start} — ${end}`), description)
    list.append(row)
  }
  get('schedule-list').replaceChildren(list.children.length ? list : empty('今天还没有日程。可以添加事项或重新生成。'))
  const other = get('agenda-unmatched')
  const unmatched = (data.unmatched_activities || []).filter(row => row.source !== 'conversation')
  other.hidden = !unmatched.length
  const otherList = element('ul')
  for (const row of unmatched) otherList.append(element('li', '',
    [row.title, outcomeLabels[row.outcome], stamp(row.started_at)].filter(Boolean).join(' · ')))
  other.replaceChildren(element('h3', '', '未与日程匹配的实际活动'), otherList)
  const history = get('agenda-history')
  history.hidden = !(data.agenda_history || []).length
  const expanded = new Set([...history.querySelectorAll('details[open]')].map(node => node.dataset.date))
  const groups = (data.agenda_history || []).map(day => {
    const group = element('details')
    group.dataset.date = day.date
    group.open = expanded.has(day.date)
    const list = element('ul')
    for (const row of day.items) list.append(element('li', '', `${row.start}–${row.end} ${row.title} · ${agendaLabels[row.status]}`))
    group.append(element('summary', '', day.date), list)
    return group
  })
  history.replaceChildren(element('h3', '', '近七天日程核对'), ...groups)
}

function updateRecords(data) {
  const heart = data.heart_panel
  const proactive = data.proactive_panel
  const proactiveReason = data.availability === '已启用' ? proactive.reason : data.availability
  factList(get('proactive-overview'), [
    ['今日触达', `${proactive.used} / ${proactive.limit}`],
    ['上次主动尝试', stamp(proactive.last)],
    ['当前状态', proactiveReason],
    ...(proactive.motive ? [['主动动机', proactive.motive]] : []),
    ...(data.proactive_status ? [['发送回执', receiptNames[data.proactive_status] || data.proactive_status]] : []),
    ...(proactive.ready_at && data.availability === '已启用' ? [['下次可检查', stamp(proactive.ready_at)]] : []),
  ])
  factList(get('injection-log'), [
    ['作用范围', data.settings.scope.owner_umo ? '此人格的绑定私聊' : '尚未绑定私聊'],
    ['最近附加心境', stamp(heart.last_injection)],
    ['运行状态', data.availability],
  ])
  setText('turn-source', heart.turn_source || '')
  fillList(get('turns'), heart.recent_turns.map(row => {
    const entry = element('article', 'entry')
    const heading = element('header')
    heading.append(element('strong', '', row.role === 'assistant' ? data.persona : '主要用户'), element('small', '', stamp(row.at)))
    entry.append(heading, element('p', '', row.text))
    return entry
  }), '还没有通过电子姬接续的私聊。')
  setText('knowledge-summary', `已选 ${data.knowledge_sources} 个知识来源${data.migration.life_sections ? ` · 已迁入 ${data.migration.life_sections} 类生活资料` : ''}。`)
}

function wrapField(name, input, opt = '') {
  const field = element('label', `field ${opt}`.trim())
  const label = element('span', '', name)
  field.append(...(opt === 'switch' ? [input, label] : [label, input]))
  return field
}

function fieldInput(spec, value) {
  const input = element(spec.type === 'text' ? 'textarea' : 'input')
  if (spec.type === 'bool') {
    input.type = 'checkbox'
    input.checked = value
  } else {
    if (spec.type === 'int') {
      input.type = 'number'
      input.step = 1
      input.required = true
      if (spec.min !== undefined) input.min = spec.min
      if (spec.max !== undefined) input.max = spec.max
    }
    input.value = value
  }
  return input
}

function fields(data, draft, section, excluded = []) {
  return Object.entries(data.schema[section].items).filter(([key]) => !excluded.includes(key)).map(([key, spec]) => {
    const input = fieldInput(spec, draft[section][key] ?? spec.default)
    input.addEventListener('input', () => {
      draft[section][key] = spec.type === 'bool' ? input.checked : spec.type === 'int' ? input.valueAsNumber : input.value
      markDirty()
    })
    return wrapField(spec.description, input, spec.type === 'bool' ? 'switch' : '')
  })
}

function settingsCard(title, children) {
  const card = element('section', 'card')
  const container = element('div', 'fields')
  container.append(...children)
  card.append(element('h2', '', title), container)
  return card
}

function createRelationship(data, draft) {
  const container = element('div', 'relationship-config')
  const rangeBox = element('div', 'stage-control')
  const range = element('input')
  const options = [...data.relationship_stages]
  const existing = draft.relationship.stage
  if (!options.some(stage => stage.key === existing || stage.label === existing)) {
    options.unshift({key: existing, label: existing || '未设置', description: existing
      ? '此阶段来自现有配置。可继续保留，也可选择下方的标准阶段。'
      : '选择适合当前人格和主要用户的关系阶段。'})
  }
  range.type = 'range'
  range.min = '0'
  range.max = String(options.length - 1)
  range.step = '1'
  range.id = 'relationship-stage'
  range.setAttribute('aria-describedby', 'stage-description')
  const heading = element('div', 'stage-head')
  const label = element('label', '', '当前关系阶段')
  label.htmlFor = range.id
  const result = element('output')
  result.setAttribute('for', range.id)
  heading.append(label, result)
  const description = element('p', 'stage-description')
  description.id = 'stage-description'
  const stops = element('div', 'stage-stops')
  stops.style.setProperty('--stops', options.length)
  const choose = (index, save) => {
    const stage = options[index]
    range.value = String(index)
    range.setAttribute('aria-valuetext', stage.label)
    result.textContent = stage.label
    description.textContent = stage.description
    for (const [idx, button] of [...stops.children].entries()) button.setAttribute('aria-pressed', String(idx === index))
    if (save) {
      draft.relationship.stage = stage.label === '未设置' && !stage.key ? '' : stage.label
      markDirty()
    }
  }
  for (const [index, stage] of options.entries()) {
    const button = element('button', '', stage.label)
    button.type = 'button'
    button.title = stage.description
    button.addEventListener('click', () => choose(index, true))
    stops.append(button)
  }
  range.addEventListener('input', () => choose(Number(range.value), true))
  choose(options.findIndex(stage => stage.key === existing || stage.label === existing), false)
  rangeBox.append(heading, range, stops, description)
  container.append(rangeBox, ...fields(data, draft, 'scope'), ...fields(data, draft, 'relationship', ['stage']))
  return container
}

function createExpression(data, draft) {
  return Object.entries(data.expression_groups).map(([title, values]) => {
    const group = element('fieldset', 'subgroup')
    const options = element('div', 'choices')
    for (const value of values) {
      const label = element('label')
      const box = element('input')
      box.type = 'checkbox'
      box.checked = draft.emotion[value] !== false
      box.addEventListener('input', () => { draft.emotion[value] = box.checked; markDirty() })
      label.append(box, element('span', '', value))
      options.append(label)
    }
    group.append(element('legend', '', title), options)
    return group
  })
}

function createRules(draft) {
  const slots = JSON.parse(draft.life.schedule || '[]')
  const root = element('div', 'rules')
  const update = () => {
    draft.life.schedule = JSON.stringify(slots)
    markDirty()
  }
  const render = () => {
    root.replaceChildren(...slots.map((slot, index) => {
      const row = element('div', 'rule')
      const items = [
        ['title', '事项', 'text'], ['date', '日期（可选）', 'date'], ['start', '开始', 'time'], ['end', '结束', 'time'],
        ['kind', '类型', 'select'], ['fixed', '固定', 'checkbox'],
      ]
      for (const [key, label, type] of items) {
        const input = element(type === 'select' ? 'select' : 'input')
        if (type === 'select') {
          for (const [value, text] of Object.entries(activityKinds)) input.add(new Option(text, value))
        } else input.type = type
        if (type === 'checkbox') input.checked = Boolean(slot[key])
        else input.value = slot[key] || ''
        if (key === 'title') input.maxLength = 150
        input.required = ['title', 'start', 'end'].includes(key)
        input.addEventListener('input', () => {
          slot[key] = type === 'checkbox' ? input.checked : input.value
          update()
        })
        const field = wrapField(label, input)
        if (key === 'fixed') field.classList.add('rule-fixed')
        row.append(field)
      }
      const remove = element('button', 'remove', '删除')
      remove.type = 'button'
      remove.setAttribute('aria-label', `删除第 ${index + 1} 项日程`)
      remove.addEventListener('click', () => { slots.splice(index, 1); update(); render() })
      row.append(remove)
      return row
    }))
    if (!slots.length) root.append(empty('尚未设置固定或手动事项。'))
    get('add-slot').disabled = slots.length >= 48
  }
  get('add-slot').onclick = () => {
    const unique = Array.from(crypto.getRandomValues(new Uint32Array(2)), value => value.toString(36)).join('-')
    slots.push({id: `planned-${unique}`, title: '', date: '', start: '09:00', end: '10:00', kind: 'routine', fixed: false})
    update()
    render()
    root.lastElementChild.querySelector('input').focus()
  }
  render()
  return root
}

function renderEditors(data, draft) {
  get('relationship-editor').replaceChildren(createRelationship(data, draft))
  get('expression-editor').replaceChildren(...createExpression(data, draft))
  get('schedule-editor').replaceChildren(createRules(draft))
  get('life-fields').replaceChildren(...fields(data, draft, 'life', ['schedule']))
  get('life-extra-fields').replaceChildren(settingsCard('天气与提醒', fields(data, draft, 'weather')), settingsCard('虚拟周期', fields(data, draft, 'cycle')))
  get('proactive-fields').replaceChildren(...fields(data, draft, 'proactive'))
  get('delivery-fields').replaceChildren(...fields(data, draft, 'delivery'))
  const lifeKeys = ['dreams', 'yesterday', 'story', 'meals', 'meal_care', 'meal_feedback', 'diagnostic_review', 'conversation_receipts', 'diary_derivatives']
  const chatKeys = Object.keys(data.schema.continuity.items).filter(key => !lifeKeys.includes(key))
  get('life-continuity-fields').replaceChildren(settingsCard('生活连续性', fields(data, draft, 'continuity', chatKeys)))
  get('chat-continuity-fields').replaceChildren(settingsCard('对话承接与表达学习', fields(data, draft, 'continuity', lifeKeys)))
  renderWorld(data, draft)
  const library = ['wardrobe_items', 'wardrobe_outfits', 'reference_catalog', 'wardrobe_asset_map', 'wardrobe_tendency', 'use_image_extension_library']
  const photo = ['selfie', 'selfie_scene', 'reference_path']
  const allMedia = Object.keys(data.schema.media.items)
  const openWardrobe = button('前往角色衣柜', 'text-button')
  openWardrobe.onclick = () => {
    activeTab('world', true)
    get('world-nav').querySelector('[data-chapter="wardrobe"]').click()
  }
  get('media-fields').replaceChildren(
    settingsCard('图片理解', fields(data, draft, 'media', [...photo, ...library])),
    settingsCard('自拍', [...fields(data, draft, 'media', allMedia.filter(key => !photo.includes(key))), openWardrobe]),
  )
}

function renderWorld(data, draft) {
  const chapters = {
    character: ['角色设定', ['character']], wardrobe: ['角色衣柜', []], world: ['世界设定', ['world', 'adaptation']],
    sources: ['引用资料', ['sources']], owner: ['主要用户资料', ['owner']],
  }
  const nav = get('world-nav')
  const content = get('world-fields')
  const navigation = Object.entries(chapters).map(([key, [label]]) => {
    const chapter = button(label)
    chapter.dataset.chapter = key
    chapter.onclick = () => showChapter(key)
    return chapter
  })
  nav.replaceChildren(...navigation)
  const sections = new Map()
  function showChapter(key) {
    currentChapter = key
    for (const chapter of navigation) chapter.setAttribute('aria-pressed', String(chapter.dataset.chapter === key))
    if (!sections.has(key)) {
      const [label, keys] = chapters[key]
      const section = element('section', 'world-section fields')
      section.append(element('h3', '', label))
      if (key === 'wardrobe') {
        const options = ['wardrobe_tendency', 'use_image_extension_library']
        const excluded = Object.keys(data.schema.media.items).filter(item => !options.includes(item))
        section.append(...fields(data, draft, 'media', excluded))
        if (!wardrobeViews.has(data.persona)) wardrobeViews.set(data.persona, {})
        section.append(createWardrobe({persona: data.persona, settings: draft.media, bridge, onChange: markDirty,
          view: wardrobeViews.get(data.persona)}))
      } else {
        const excluded = Object.keys(data.schema.worldbook.items).filter(item => !keys.includes(item))
        section.append(...fields(data, draft, 'worldbook', excluded))
      }
      sections.set(key, section)
    }
    content.replaceChildren(sections.get(key))
  }
  showChapter(currentChapter)
}

function render(data, forceEditor = false) {
  state = data
  const picker = get('persona')
  if (picker.options.length !== data.personas.length + 1 || data.personas.some((id, index) => picker.options[index + 1].value !== id)) {
    picker.replaceChildren(new Option('请选择人格', ''), ...data.personas.map(id => new Option(id, id)))
  }
  picker.value = data.persona
  get('workspace-content').hidden = !data.persona
  updateOverview(data)
  diary.update(data)
  if (data.persona) {
    updateHeart(data)
    companionReview.update(data)
    updateSchedule(data)
    updateRecords(data)
    if (currentTab === 'creative') creative.open(data.persona)
    if (currentTab === "statistics") renderStatistics(get("pane-statistics"), data.statistics, data.proactive_panel)
    const changed = !dirty.has(data.persona) && JSON.stringify(drafts.get(data.persona)) !== JSON.stringify(data.settings)
    if (editingPersona !== data.persona || forceEditor || changed) {
      editingPersona = data.persona
      if (!dirty.has(data.persona) || !drafts.has(data.persona)) drafts.set(data.persona, structuredClone(data.settings))
      renderEditors(data, drafts.get(data.persona))
    }
  } else {
    editingPersona = undefined
  }
  statusControls()
}

async function action(request, {message, schedule = false, renderOptions = false, beforeRender} = {}) {
  if (busy) return
  interaction += 1
  busy = true
  statusControls()
  if (schedule) scheduleNotice('正在生成今天的弹性日程…')
  else feedback()
  try {
    const data = dataOf(await request())
    if (beforeRender) beforeRender()
    render(data, renderOptions)
    if (schedule) scheduleNotice('后续日程已更新。固定事项、已开始的安排和回执已保留。')
    else if (message) feedback(message)
  } catch (error) {
    if (schedule) scheduleNotice(error.message || '生成失败', true)
    else feedback(error.message || '操作失败', true)
    if (state) get('persona').value = state.persona
  } finally {
    busy = false
    statusControls()
  }
}

get('persona').addEventListener('change', event => {
  const chosen = event.target.value
  diary.lock()
  scheduleNotice()
  void action(() => bridge.apiPost('page/persona', {persona: chosen}))
})
get('refresh').addEventListener('click', () => action(() => bridge.apiGet('page/state'), {message: '状态已刷新。'}))
get('regenerate').addEventListener('click', () => action(() => bridge.apiPost('page/schedule', {persona: state.persona}), {schedule: true}))
get('discard').addEventListener('click', () => {
  dirty.delete(state.persona)
  scheduleNotice()
  render(state, true)
  feedback('已撤销未保存的修改。')
})

get('settings-form').addEventListener('submit', event => {
  event.preventDefault()
  if (!dirty.has(state?.persona) || busy) return
  const invalid = [...event.currentTarget.elements].find(control => control.willValidate && !control.validity.valid)
  if (invalid) {
    const pane = invalid.closest('[role="tabpanel"]')
    if (pane) activeTab(pane.id.slice('pane-'.length))
    const details = invalid.closest('details')
    if (details) details.open = true
    invalid.reportValidity()
    return
  }
  const persona = state.persona
  const settings = drafts.get(persona)
  void action(() => bridge.apiPost('page/persona', {persona, settings}), {
    message: '配置已保存。',
    renderOptions: true,
    beforeRender: () => { dirty.delete(persona); scheduleNotice() },
  })
})

await action(async () => {
  await bridge.ready()
  return bridge.apiGet('page/state')
})

setInterval(async () => {
  if (document.hidden || busy || refreshPending) return
  refreshPending = true
  const before = interaction
  try {
    const data = dataOf(await bridge.apiGet('page/state'))
    if (!busy && before === interaction) render(data)
  } catch {
    // An automatic read can be retried at the next interval or via 刷新状态.
  } finally {
    refreshPending = false
  }
}, 60000)
