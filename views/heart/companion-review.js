import {button, element, field} from './ui.js'

const agreementStatus = {open: '待完成', completed: '已完成', cancelled: '已取消'}
const styleStatus = {pending: '待审核', approved: '已通过，待应用', applied: '已应用', rejected: '已驳回', withdrawn: '已撤回'}
const styleSource = {learned: '从私聊学习', legacy: '旧档案', manual: '手动填写'}

export function createCompanionReview(agreementRoot, styleRoot, send) {
  let data
  let scope
  let rendered
  let editor

  function mutate(section, revision, payload, message) {
    const {persona, review_generation: generation} = data
    send({persona, generation, section, revision, ...payload}, message, () => {
      editor = undefined
      rendered = undefined
    })
  }

  function control(label, handler, style = '') {
    const node = button(label, style)
    node.addEventListener('click', handler)
    return node
  }

  function open(section, key, value, revision) {
    editor = {section, key, value, revision}
    render()
    const root = section === 'agreement' ? agreementRoot : styleRoot
    root.querySelector('textarea')?.focus()
  }

  function editBox(label, min, max, save) {
    const input = element('textarea')
    input.rows = 2
    input.minLength = min
    input.maxLength = max
    input.required = true
    input.value = editor.value
    input.addEventListener('input', () => { editor.value = input.value; input.setCustomValidity('') })
    const box = element('div', 'fields review-editor')
    const footer = element('div', 'toolbar')
    footer.append(control(editor.section === 'agreement' ? '保存约定' : '保存草稿', () => {
      const value = input.value.trim()
      if (value.length < min || value.length > max) input.setCustomValidity(`请输入 ${min}–${max} 字`)
      if (input.reportValidity()) save(value, editor.revision)
    }, 'primary'), control('返回', () => { editor = undefined; render() }))
    box.append(field(label, input), footer)
    return box
  }

  function renderAgreement(row) {
    const item = element('div', 'compact-item')
    const label = [agreementStatus[row.status], row.source === 'imported' ? '从旧档案迁入' : ''].filter(Boolean).join(' · ')
    item.append(element('strong', '', row.topic), element('small', '', label))
    if (editor?.section === 'agreement' && editor.key === row.id) {
      item.append(editBox('约定内容', 3, 180, (topic, revision) => {
        mutate('agreement', revision, {id: row.id, action: 'edit', topic}, '约定已修改。')
      }))
      return item
    }
    const toolbar = element('div', 'toolbar review-actions')
    const change = (action, message) => mutate('agreement', row.revision, {id: row.id, action}, message)
    toolbar.append(control('编辑', () => open('agreement', row.id, row.topic, row.revision)))
    if (row.status === 'open') {
      toolbar.append(control('完成', () => change('complete', '约定已完成。')),
        control('取消约定', () => change('cancel', '约定已取消。')))
    } else {
      toolbar.append(control('恢复待完成', () => change('reopen', '约定已恢复。')))
    }
    item.append(toolbar)
    return item
  }

  function renderStyle(scene, review) {
    const draft = review.drafts[scene]
    const active = review.active[scene]
    const item = element('div', 'compact-item')
    item.append(element('strong', '', scene))
    if (active) item.append(element('small', '', `生效规则 · ${active.preference}`))
    if (draft && draft.status !== 'applied') {
      item.append(element('small', '', `${styleStatus[draft.status]} · ${styleSource[draft.source]} · ${draft.preference}`))
    }
    if (editor?.section === 'style' && editor.key === scene) {
      item.append(editBox('措辞偏好', 1, 180, (preference, revision) => {
        mutate('style', revision, {scene, action: 'edit', preference}, '草稿已保存，等待审核。')
      }))
      return item
    }
    const change = (action, message) => mutate('style', review.revision, {scene, action}, message)
    const toolbar = element('div', 'toolbar review-actions')
    toolbar.append(control('编辑草稿', () => open('style', scene, draft?.preference || active?.preference || '', review.revision)))
    if (draft?.status === 'pending') toolbar.append(control('审核通过', () => change('approve', '审核已通过，点击应用后生效。')))
    if (draft?.status === 'approved') toolbar.append(control('应用', () => change('apply', '表达规则已应用。'), 'primary'))
    if (['pending', 'approved'].includes(draft?.status)) toolbar.append(control('驳回', () => change('reject', '草稿已驳回。')))
    if (active) toolbar.append(control('撤回应用', () => change('withdraw', '表达规则已撤回。')))
    item.append(toolbar)
    return item
  }

  function render() {
    if (!data.settings.scope.owner_umo) {
      agreementRoot.replaceChildren()
      styleRoot.replaceChildren(element('p', 'muted', '请先保存绑定私聊。'))
      return
    }
    const {agreements} = data.heart_panel
    const expanded = agreementRoot.querySelector('details')?.open
    const active = agreements.filter(row => row.status === 'open')
    const closed = agreements.filter(row => row.status !== 'open')
    const items = element('div', 'compact-list')
    items.append(...active.map(renderAgreement))
    agreementRoot.replaceChildren(element('h3', 'subheading', '约定'),
      active.length ? items : element('p', 'muted', '暂无待完成的约定。'))
    if (closed.length) {
      const history = element('details')
      history.open = Boolean(expanded || editor?.section === 'agreement')
      const list = element('div', 'compact-list')
      list.append(...closed.map(renderAgreement))
      history.append(element('summary', '', `已结束的约定（${closed.length}）`), list)
      agreementRoot.append(history)
    }

    const review = data.style_review
    const rows = element('div', 'compact-list')
    const scenes = review.scenes.filter(scene => review.drafts[scene] || review.active[scene] ||
      (editor?.section === 'style' && editor.key === scene))
    rows.append(...scenes.map(scene => renderStyle(scene, review)))
    const available = review.scenes.filter(scene => !scenes.includes(scene))
    styleRoot.replaceChildren(rows)
    if (available.length && !editor) {
      const choose = element('select')
      choose.setAttribute('aria-label', '新增规则的表达场景')
      choose.append(...available.map(scene => new Option(scene, scene)))
      const toolbar = element('div', 'toolbar')
      toolbar.append(choose, control('新增草稿', () => open('style', choose.value, '', review.revision)))
      styleRoot.append(toolbar)
    }
  }

  return {
    update(next) {
      const key = JSON.stringify([next.persona, next.review_generation])
      if (key !== scope) editor = undefined
      const version = JSON.stringify([key, next.heart_panel.agreements, next.style_review])
      data = next
      scope = key
      if (version !== rendered) {
        rendered = version
        render()
      }
    },
  }
}
