import {element} from './ui.js'

const number = new Intl.NumberFormat('zh-CN')
const time = new Intl.DateTimeFormat('zh-CN', {timeZone: 'Asia/Shanghai', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23'})
const tasks = {
  creative_project: '创作立项', creative_outline: '创作大纲', creative_review: '创作审校',
  creative_extract: '创作记忆', creative_writing: '作品续写', schedule: '生成日程', activity: '细化活动', diary: '撰写日记', diary_review: '复核日记',
  proactive_motive: '主动动机', proactive_draft: '起草主动消息', proactive_review: '复核主动消息',
  dreams: '梦境', yesterday: '昨日摘要', story: '生活剧情', diagnostic_review: '每日诊断',
  expression_learning: '表达学习', semantic_review: '私聊语义复核', voice_translation: '语音翻译',
  diary_derivatives: '日记线索提取', action_recipient: '动作称呼校正', voice_narration: '语音旁白拆分', vision: '图片理解', other: '其他调用',
}
const statuses = {
  candidate: '选中候选', approved: '动机通过', deferred: '暂缓', blocked: '拦截',
  reserved: '预留发送', delivered: '已送达', archived: '已归档', unconfirmed: '送达待确认',
}
const sources = {
  creative: '创作分享', reminder: '便签', weather: '天气', schedule: '日程', story: '剧情', diary: '日记',
  activity: '活动', meal_care: '饭点关心', open_loop: '未完话题',
}
const lanes = {ordinary: '普通主动', reminder: '便签提醒', weather: '天气提醒'}

function card(title) {
  const box = element('section', 'card')
  box.append(element('h2', '', title))
  return box
}

function table(headers, rows) {
  const wrapper = element('div', 'stats-scroll')
  const table = element('table', 'list-table')
  const head = table.createTHead().insertRow()
  for (const label of headers) {
    const th = element('th', '', label)
    th.scope = 'col'
    head.append(th)
  }
  const body = table.createTBody()
  for (const values of rows) {
    const row = body.insertRow()
    for (const value of values) row.insertCell().textContent = value
  }
  wrapper.append(table)
  return wrapper
}

function chart(rows, metrics) {
  const chart = element('div', 'stats-chart')
  const max = Math.max(1, ...rows.map(row => metrics.reduce((total, [key]) => total + row[key], 0)))
  const legend = element('div', 'stats-legend')
  for (const [key, title] of metrics) {
    const item = element('span')
    item.append(element('i', `stat-color-${key}`), document.createTextNode(title))
    legend.append(item)
  }
  for (const row of rows) {
    const line = element('div', 'stats-chart-row')
    const bar = element('div', 'stats-bar')
    bar.setAttribute('aria-hidden', 'true')
    for (const [key] of metrics) {
      const part = element('span', `stat-color-${key}`)
      part.style.width = `${row[key] / max * 100}%`
      bar.append(part)
    }
    const caption = metrics.map(([key, title]) => `${title} ${number.format(row[key])}`).join(' · ')
    line.append(element('time', '', row.day.slice(5)), bar, element('small', 'muted', caption))
    chart.append(line)
  }
  chart.prepend(legend)
  return chart
}

export function renderStatistics(root, stats, proactive) {
  if (!stats) return
  const overview = card('主动私聊')
  const metrics = element('div', 'stats-metrics')
  const summary = [
    ['今日尝试 / 上限', `${proactive.used} / ${proactive.limit}`],
    ['连续未回应', number.format(stats.unanswered)],
    ['实际间隔倍率', `× ${stats.multiplier}`],
    ['当前状态', proactive.reason],
  ]
  for (const [label, value] of summary) {
    const item = element('div')
    item.append(element('span', 'muted', label), element('strong', '', value))
    metrics.append(item)
  }
  overview.append(metrics)
  const pending = Object.entries(proactive.waits || {})
  if (pending.length) overview.append(table(['等待中的触达', '原因', '下次可检查'], pending.map(([lane, wait]) => [
    lanes[lane], wait.reason, wait.retry_at ? time.format(new Date(wait.retry_at * 1000)) : '—',
  ])))
  overview.append(chart(stats.contacts, [['sent', '已送达'], ['uncertain', '待确认'], ['blocked', '候选拦截或暂缓']]))
  const usage = card('模型用量 · 最近 7 天')
  usage.append(element('p', 'muted', '统计由电子姬发起的模型调用。Token 以提供方实际返回为准，缓存量包含在输入量内。'))
  const days = stats.days.map(day => ({day, input: 0, output: 0}))
  const totals = new Map()
  for (const row of stats.usage) {
    const daily = days.find(item => item.day === row.day)
    daily.input += row.input
    daily.output += row.output
    const key = JSON.stringify([row.task, row.provider])
    if (!totals.has(key)) totals.set(key, {task: row.task, provider: row.provider, calls: 0, reported: 0, input: 0, output: 0, cached: 0})
    const total = totals.get(key)
    for (const metric of ['calls', 'reported', 'input', 'output', 'cached']) total[metric] += row[metric]
  }
  if (totals.size) {
    usage.append(chart(days, [['input', '输入'], ['output', '输出']]))
    usage.append(table(['任务', '提供方', '调用', '有用量回执', '输入', '输出', '缓存输入'],
      [...totals.values()].sort((a, b) => (b.input + b.output) - (a.input + a.output)).map(row => [
        tasks[row.task] || row.task, row.provider, number.format(row.calls), `${row.reported} / ${row.calls}`,
        ...['input', 'output', 'cached'].map(key => row.reported ? number.format(row[key]) : '—'),
      ])))
  } else usage.append(element('p', 'empty', '这 7 天还没有记录到电子姬的模型调用。'))
  const audit = card('最近主动审计')
  const previousFilter = root.querySelector(".stats-audit-filter")?.value || ""
  const filter = element('select', 'stats-audit-filter')
  filter.setAttribute('aria-label', '筛选主动审计状态')
  filter.add(new Option('全部状态', ''))
  for (const [key, title] of Object.entries(statuses)) filter.add(new Option(title, key))
  const history = element('div')
  function showAudit() {
    const rows = stats.audit.filter(row => !filter.value || row.status === filter.value)
    history.replaceChildren(rows.length ? table(['北京时间', '状态', '来源', '候选', '原因'], rows.map(row => [
      time.format(new Date(row.at * 1000)), statuses[row.status] || row.status, sources[row.source] || row.source || '—',
      row.title || '—', row.reason,
    ])) : element('p', 'empty', '暂无此状态的主动审计记录。'))
  }
  filter.value = previousFilter
  filter.onchange = showAudit
  showAudit()
  audit.append(filter, history)
  root.replaceChildren(overview, usage, audit)
}
