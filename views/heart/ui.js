export function element(tag, css = '', text = '') {
  const node = document.createElement(tag)
  if (css) node.className = css
  if (text !== '') node.textContent = text
  return node
}

export function button(text, style = '') {
  const control = element('button', style, text)
  control.type = 'button'
  return control
}

export function field(label, control) {
  const wrapper = element('label', 'field')
  wrapper.append(element('span', '', label), control)
  return wrapper
}

export function dataOf(response) {
  if (!response || response.status === 'error') throw new Error(response?.message || '操作失败')
  return response.status === 'ok' ? response.data : response
}
