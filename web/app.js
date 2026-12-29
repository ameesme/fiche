const $ = (id) => document.getElementById(id)
const NAMES = { claude: 'Claude', chatgpt: 'ChatGPT', deepseek: 'DeepSeek', grok: 'Grok', gemini: 'Gemini', 'claude-code': 'Claude Code', codex: 'Codex', pi: 'pi' }
const ROLES = { user: 'You', assistant: 'Assistant' }
const LOGOS = { chatgpt: 'openai', 'claude-code': 'claudecode', Anthropic: 'anthropic', OpenAI: 'openai', Google: 'google', Alibaba: 'qwen', 'Moonshot AI': 'moonshot', DeepSeek: 'deepseek', xAI: 'xai', Mistral: 'mistral', Meta: 'meta', Zhipu: 'zhipu', MiniMax: 'minimax' }
const MODELS = { claude: 'claude', gpt: 'openai', codex: 'openai', gemini: 'gemini', gemma: 'google', qwen: 'qwen', kimi: 'kimi', deepseek: 'deepseek', grok: 'grok', mistral: 'mistral', llama: 'meta', glm: 'zhipu', minimax: 'minimax' }
const SIZES = ['1 message', '2 to 5 messages', '6 to 20 messages', 'Over 20 messages']
const FACETS = {
  month: { label: 'Month', name: (value) => month(value) },
  project: { label: 'Project', name: (value) => folder(value) },
  model: { label: 'Model', name: (value) => value.endsWith('/unknown') ? 'Unknown model' : value.split('/').at(-1), logo: (value) => MODELS[Object.keys(MODELS).find((word) => value.toLowerCase().includes(word))] ?? LOGOS[value.split('/')[0]] },
  provider: { label: 'Source', name: (value) => name(value), logo: (value) => sourceLogo(value) },
  size: { label: 'Size', name: (value) => value },
}
const state = { q: '', month: [], project: [], model: [], provider: [], size: [], sort: 'date', all: '' }
let loaded = 0
let months = []
let facets = []
let listed = ''
let models = []
let total = 0
let loading = false
let pinned = ''
let kept = 0
let opened = ''
let latest = 0
let polling = false
let scanned = false
let refused = []
let range = []
let separated = ''
let dated = ''


const escape = (text) => String(text ?? '').replace(/[&<>"']/g, (c) => `&#${c.charCodeAt()};`)
const name = (provider) => NAMES[provider] ?? provider
const number = (n) => (n ?? 0).toLocaleString('en')
const sourceLogo = (provider) => LOGOS[provider] ?? provider
const logo = (id) => id ? `<svg class="logo" aria-hidden="true"><use href="logos.svg#${escape(id)}"/></svg>` : ''
const plural = (n, word) => `${number(n)} ${word}${n === 1 ? '' : 's'}`
const date = (t, time) => t ? new Date(t * 1000).toLocaleString('en-GB', { dateStyle: 'medium', ...(time && { timeStyle: 'short' }) }) : 'undated'
const month = (m) => new Date(`${m}-15`).toLocaleString('en-GB', { month: 'short', year: 'numeric' })
const query = (extra) => new URLSearchParams(Object.entries({ ...state, ...extra }).flatMap(([key, value]) => [value].flat().filter(Boolean).map((v) => [key, v])))
const folder = (path) => path.split('/').filter(Boolean).slice(-2).join('/')

const mark = (link, on) => on ? link.setAttribute('aria-current', 'page') : link.removeAttribute('aria-current')

function say(text) {
  $('announce').textContent = ''
  setTimeout(() => { $('announce').textContent = text }, 100)
}

function fail(error) {
  $('count').textContent = error.message
  say(error.message)
}

async function get(path) {
  const response = await fetch(path)
  const body = await response.json()
  if (!response.ok) throw new Error(body.error)
  return body
}

function inline(text) {
  return text.split(/(`[^`\n]+`)/).map((piece) => piece.length > 2 && piece.startsWith('`') && piece.endsWith('`')
    ? `<code>${escape(piece.slice(1, -1))}</code>`
    : escape(piece)
      .replace(/\[([^\]\n]+)\]\((https?:[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noreferrer">$1</a>')
      .replace(/\*\*(?=\S)([^\n]+?)\*\*/g, '<strong>$1</strong>')
      .replace(/(^|[\s(])\*(?=\S)([^*\n]+?)\*(?=[\s).,;:!?]|$)/g, '$1<em>$2</em>')).join('')
}

function markdown(text, plain) {
  return text.split(/(^ {0,3}```[^\n]*\n[\s\S]*?(?:^ {0,3}```[ \t]*$|$(?![\s\S])))/m).map((block) => {
    if (/^ {0,3}```/.test(block)) return `<pre><code>${escape(block.replace(/^[^\n]*\n/, '').replace(/\n? {0,3}```\s*$/, ''))}</code></pre>`
    if (plain) return block.trim() && `<p class="plain">${escape(block.trim())}</p>`
    return block.split(/\n{2,}/).filter((p) => p.trim()).map(paragraph).join('')
  }).join('')
}

function paragraph(text) {
  const rows = text.replace(/^\n+|\s+$/g, '').split('\n')
  const heading = rows[0].match(/^#{1,6} (.*)/)
  if (heading) return `<h4>${inline(heading[1])}</h4>${rows.length > 1 ? paragraph(rows.slice(1).join('\n')) : ''}`
  if (rows.length === 1 && /^([-*_] ?){3,}$/.test(rows[0])) return ''
  if (rows.length > 1 && /^\s*\|?[\s:|-]+$/.test(rows[1]) && rows[0].includes('|')) {
    const cells = (row, tag) => `<tr>${row.trim().replace(/^\||\|$/g, '').split('|').map((c) => `<${tag}>${inline(c.trim())}</${tag}>`).join('')}</tr>`
    return `<table>${cells(rows[0], 'th')}${rows.slice(2).map((r) => cells(r, 'td')).join('')}</table>`
  }
  if (rows.every((r) => /^>/.test(r))) return `<blockquote>${rows.map((r) => inline(r.replace(/^> ?/, ''))).join('<br>')}</blockquote>`
  const start = rows.findIndex((r) => /^\s*([-*+]|\d+[.)]) /.test(r))
  if (start > 0) return paragraph(rows.slice(0, start).join('\n')) + paragraph(rows.slice(start).join('\n'))
  if (start === 0) {
    const ordered = /^\s*\d/.test(rows[0])
    const items = []
    for (const row of rows) {
      const item = row.match(/^(\s*)([-*+]|\d+[.)]) (.*)/)
      if (item) items.push(`<li style="margin-left:${Math.min(item[1].length, 12) * 8 + 4}px">${inline(item[3])}`)
      else items[items.length - 1] += `<br>${inline(row.trim())}`
    }
    return ordered ? `<ol start="${parseInt(rows[0])}">${items.join('')}</ol>` : `<ul>${items.join('')}</ul>`
  }
  return `<p>${rows.map(inline).join('<br>')}</p>`
}

const narrow = matchMedia('(width < 860px)')
let facet = FACETS[localStorage.getItem('fiche-facet')] ? localStorage.getItem('fiche-facet') : 'month'

const filtering = () => document.body.classList.contains('is-filtering')
const reading = () => narrow.matches && document.body.classList.contains('is-reading')
const madeBy = (maker) => models.filter((m) => m.maker === maker).map((m) => m.value)
const makers = () => [...new Set(models.map((m) => m.maker))]
const whole = (maker) => madeBy(maker).every((value) => state.model.includes(value))

function picks() {
  const groups = makers().filter((maker) => madeBy(maker).length > 1 && whole(maker))
  const covered = groups.flatMap(madeBy)
  const single = Object.keys(FACETS).flatMap((key) => state[key].filter((value) => key !== 'model' || !covered.includes(value))
    .map((value) => ({ key, value, label: FACETS[key].name(value), logo: FACETS[key].logo?.(value) })))
  return [...groups.map((maker) => ({ key: 'maker', value: maker, label: maker, logo: LOGOS[maker] })), ...single]
}

const checkbox = '<span class="checkbox"></span>'

function render(target, html) {
  if (target.html === html) return
  const focused = target.contains(document.activeElement) && Object.entries(document.activeElement.dataset)
  target.innerHTML = target.html = html
  if (!focused) return
  const buttons = [...target.querySelectorAll('button')]
  const next = buttons.find((b) => focused.every(([key, value]) => b.dataset[key] === value)) ?? buttons[0] ?? $('q')
  next.focus({ preventScroll: true })
}

function drawTags() {
  $('reader').querySelectorAll('.meta button').forEach((tag) => tag.setAttribute('aria-pressed', state[tag.dataset.key].includes(tag.dataset.value)))
}

function drawFilters() {
  drawTags()
  const chips = [...picks(), ...state.all ? [{ key: 'all', value: '', label: 'Tool calls' }] : []]
  render($('chips'), chips.map((c) => `<button class="tag" data-key="${c.key}" data-value="${escape(c.value)}" aria-label="Remove filter ${escape(c.label)}">${logo(c.logo)}<span class="truncate">${escape(c.label)}</span><span class="cross" aria-hidden="true"></span></button>`).join('')
    + (chips.length > 1 ? '<button class="clear" data-key="" aria-label="Clear all filters">Clear</button>' : ''))
  $('tool-calls').hidden = !state.q
  $('all').checked = Boolean(state.all)
  document.querySelectorAll('[data-tab]').forEach((b) => b.setAttribute('aria-pressed', b.dataset.tab === facet))
  if (listed) render($('options'), ({ month: drawMonthOptions, model: drawModelOptions }[listed] ?? drawOptions)())
  render($('months'), drawMonthBar())
  tabStop($('options'), 'button')
  tabStop($('months'), 'button')
}

function drawOptions() {
  const { name: title, logo: icon } = FACETS[listed]
  const missing = state[listed].filter((value) => !facets.some((f) => f.value === value)).map((value) => ({ value, n: 0 }))
  const rows = [...facets, ...missing]
  if (listed === 'size') rows.sort((a, b) => SIZES.indexOf(a.value) - SIZES.indexOf(b.value))
  const top = Math.max(...rows.map((f) => f.n), 1)
  return rows.map(({ value, n }) => `<button class="option" tabindex="-1" role="checkbox" aria-checked="${state[listed].includes(value)}" data-value="${escape(value)}" title="${escape(value)}" aria-label="${escape(title(value))}, ${plural(n, 'conversation')}">${checkbox}<i class="meter" style="width:${n / top * 100}%"></i><span class="truncate">${logo(icon?.(value))}${escape(title(value))}</span><small>${number(n)}</small></button>`).join('')
}

function drawModelOptions() {
  const top = Math.max(...facets.map((f) => f.n), 1)
  const { name: title } = FACETS.model
  const groups = makers().map((maker) => {
    const values = madeBy(maker)
    const rows = facets.filter((f) => values.includes(f.value))
    const missing = whole(maker) ? [] : values.filter((value) => state.model.includes(value) && !rows.some((f) => f.value === value)).map((value) => ({ value, n: 0 }))
    return { maker, rows: [...rows, ...missing], n: rows.reduce((sum, f) => sum + f.n, 0) }
  }).filter((g) => g.rows.length || whole(g.maker)).sort((a, b) => b.n - a.n)
  return groups.map(({ maker, rows, n }) => {
    const checked = whole(maker) || (madeBy(maker).some((value) => state.model.includes(value)) ? 'mixed' : false)
    return `<button class="option maker" tabindex="-1" role="checkbox" aria-checked="${checked}" data-maker="${escape(maker)}" aria-label="${escape(maker)}, all models, ${plural(n, 'conversation')}">${checkbox}<span class="truncate">${logo(LOGOS[maker])}${escape(maker)}</span><small>${number(n)}</small></button>`
      + rows.map((f) => `<button class="option child" tabindex="-1" role="checkbox" aria-checked="${state.model.includes(f.value)}" data-value="${escape(f.value)}" title="${escape(f.value)}" aria-label="${escape(title(f.value))}, ${plural(f.n, 'conversation')}">${checkbox}<i class="meter" style="width:${f.n / top * 100}%"></i><span class="truncate">${escape(title(f.value))}</span><small>${number(f.n)}</small></button>`).join('')
  }).join('')
}

function drawMonthBar() {
  const counts = Object.fromEntries(months.map((r) => [r.month, r.conversations]))
  const years = [...new Set(range.map((m) => m.slice(0, 4)))]
  const button = (m) => `<button class="jump" tabindex="-1" data-month="${m}" aria-label="Go to ${month(m)}: ${plural(counts[m] ?? 0, 'conversation')}">${month(m).slice(0, 3)}</button>`
  return years.map((year) => `<div class="group"><h2 class="year">${year}</h2>${range.filter((m) => m.startsWith(year)).map(button).join('')}</div>`).join('')
}

function drawMonthOptions() {
  const counts = Object.fromEntries(facets.map((f) => [f.value, f.n]))
  const top = Math.max(...facets.map((f) => f.n), 1)
  return range.map((m, i) => {
    const year = m.slice(0, 4)
    const label = `${month(m)}: ${plural(counts[m] ?? 0, 'conversation')}`
    const bar = counts[m] ? Math.max(counts[m] / top * 100, 3) : 0
    return `${range[i - 1]?.startsWith(year) ? '' : `<h2 class="year">${year}</h2>`}<div class="month"><button class="only" tabindex="-1" role="checkbox" aria-checked="${state.month.includes(m)}" data-value="${m}" title="Only show ${month(m)}" aria-label="Only show ${month(m)}">${checkbox}</button><button class="jump" tabindex="-1" data-month="${m}" title="${label}" aria-label="Go to ${label}"><span>${month(m).slice(0, 3)}</span><i class="meter" style="width:${bar}%"></i></button></div>`
  }).join('')
}

// bar length is the square root of the size, full at this many messages
const FULL = 100

function row(r) {
  const snippet = r.snippet ? escape(r.snippet.replace(/\s+/g, ' ').replace(/^[^\u0002]*?(?=(?:\S+ ?){0,3}\S*\u0002)/, (cut) => cut && '…')).replaceAll('\u0002', '<mark>').replaceAll('\u0003', '</mark>') : ''
  const at = r.updated && new Date(r.updated * 1000)
  const heading = at ? at.toLocaleString('en-GB', { month: 'long', year: 'numeric' }) : 'Undated'
  const separator = heading !== separated ? `<li class="heading month"><h2>${heading}</h2></li>` : ''
  separated = heading
  const day = at ? at.toLocaleString('en-GB', { weekday: 'long', day: 'numeric', month: 'long' }) : ''
  const subheader = day && (separator || day !== dated) ? `<li class="heading day"><h3>${day}</h3></li>` : ''
  dated = day
  const facts = [r.subagent && 'subagent', state.q && plural(r.hits, 'hit')].filter(Boolean).join(', ')
  const length = `${plural(r.turns, 'message')} from you`
  const size = `title="${length}" aria-label="${length}"`
  const title = `<b class="title truncate" title="${escape(r.title)}">${escape(r.title)}</b>`
  return `${separator}${subheader}<li data-month="${at ? `${at.getFullYear()}-${String(at.getMonth() + 1).padStart(2, '0')}` : ''}"><a class="link" tabindex="-1" href="#/c/${r.id}"><div class="line">${title}<small class="facts">${escape(facts)}</small><span class="size" role="img" ${size}><i class="meter" style="width:${Math.max(Math.min(Math.sqrt(r.turns / FULL), 1) * 100, 3)}%"></i></span><span class="source" role="img" title="${escape(name(r.provider))}" aria-label="${escape(name(r.provider))}">${logo(sourceLogo(r.provider))}</span>${day ? `<span class="visually-hidden">${day}</span>` : ''}</div>${state.q && `<p class="snippet truncate">${snippet}</p>`}</a></li>`
}

// headings only push each other out while scrolling when each sits in its own block
let blocks = []

function append(html) {
  const template = document.createElement('template')
  template.innerHTML = html
  for (const item of [...template.content.children]) {
    const depth = ['month', 'day'].findIndex((name) => item.classList.contains(name))
    if (depth >= 0) {
      const block = document.createElement('div')
      const parent = depth ? blocks[0] : $('results')
      parent.append(block)
      blocks = [...blocks.slice(0, depth), block]
    }
    blocks.at(-1).append(item)
  }
}

async function search(limit = 50) {
  loaded = 0
  await load(limit)
}

async function load(limit = 50) {
  const ticket = ++latest
  const first = !loaded
  loading = true
  try {
    const by = facet
    const data = await get(`api/search?${query({ offset: loaded, limit, by })}`)
    if (ticket !== latest) return
    if (first) {
      months = data.months
      if (by === facet) {
        facets = data.facets
        listed = by
      }
      total = data.total.conversations
      separated = dated = ''
      pinned = ''
      drawFilters()
      $('results').innerHTML = total || !(state.q || picks().length) ? '' : `<li><p class="none">${picks().length ? 'Nothing found with these filters.' : 'No single message has all of these words.'}</p></li>`
      if (!reading()) scroller().scrollTop = 0
      if (filtering()) place()
      $('dock-count').textContent = $('count').textContent = state.q ? `${plural(data.total.hits, 'hit')} in ${plural(total, 'chat')}` : plural(total, 'chat')
      if (!polling) say(total ? $('count').textContent : 'No conversations found')
    }
    loaded += data.results.length
    append(data.results.map(row).join(''))
    current()
    tabStop($('results'), 'a', '[aria-current]')
  } finally {
    if (ticket === latest) loading = false
  }
  follow()
}

const scroller = () => narrow.matches ? document.querySelector('main') : $('results')
const listTop = () => scroller().getBoundingClientRect().top + (narrow.matches ? $('months').offsetHeight : 0) + ['.month', '.day'].reduce((sum, s) => sum + ($('results').querySelector(s)?.offsetHeight ?? 0), 0)

function tabStop(box, items, preferred = '[aria-checked=true], [aria-current]') {
  if (box.querySelector(`${items}[tabindex="0"]`)) return
  const first = [...box.querySelectorAll(items)].find((item) => item.matches(preferred)) ?? box.querySelector(items)
  if (first) first.tabIndex = 0
}

function rove(box, items) {
  box.addEventListener('focusin', ({ target }) => {
    const item = target.closest(items)
    if (!item) return
    box.querySelectorAll(`${items}[tabindex="0"]`).forEach((other) => { other.tabIndex = -1 })
    item.tabIndex = 0
  })
  box.addEventListener('keydown', (event) => {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
    const all = [...box.querySelectorAll(items)]
    const at = all.indexOf(event.target.closest(items))
    const row = event.target.closest('.month') ? 2 : 1
    const next = { ArrowDown: at + row, ArrowRight: at + 1, ArrowUp: at - row, ArrowLeft: at - 1, Home: 0, End: all.length - 1 }[event.key]
    if (at < 0 || next === undefined) return
    event.preventDefault()
    all[next]?.focus()
  })
}

function focusOpened() {
  const link = [...$('results').querySelectorAll('a')].find((a) => a.hash === opened) ?? $('results').querySelector('a[tabindex="0"]')
  link?.focus({ preventScroll: Boolean(link) && narrow.matches })
}

function follow() {
  if ($('archive').hidden || reading()) return
  const box = scroller()
  const left = box.scrollHeight - box.scrollTop - box.clientHeight
  if (left < 1200 && loaded < total && !loading) load().catch(() => {})
  const rows = $('results').querySelectorAll('li[data-month]:not([data-month=""])')
  const top = listTop()
  let low = 0
  let high = rows.length - 1
  while (low < high) {
    const middle = (low + high) >> 1
    if (rows[middle].getBoundingClientRect().bottom > top + 1) high = middle
    else low = middle + 1
  }
  const now = pinned || rows[left < 2 && loaded >= total && box.scrollTop ? rows.length - 1 : low]?.dataset.month
  for (const button of document.querySelectorAll('#options [data-month], #months [data-month]')) {
    if (button.dataset.month !== now) button.removeAttribute('aria-current')
    else if (!button.hasAttribute('aria-current')) {
      button.setAttribute('aria-current', 'true')
      button.scrollIntoView({ block: 'nearest', inline: 'nearest' })
    }
  }
}

async function jumpTo(m) {
  showFilters(false)
  if (state.month.length && !state.month.includes(m)) await toggle('month', m)
  const until = months.filter((r) => r.month >= m).reduce((sum, r) => sum + r.conversations, 0)
  if (!months.some((r) => r.month === m)) return
  const needed = Math.min(until + 50, total) - loaded
  if (needed > 0) await load(needed)
  const target = $('results').querySelector(`li[data-month="${m}"]`)
  if (!target) return
  scroller().scrollTop += target.getBoundingClientRect().top - listTop()
  pinned = m
  follow()
}

function current() {
  for (const link of $('results').querySelectorAll('a')) mark(link, link.hash === location.hash)
}

const isExtra = (m) => !m.active || m.role === 'tool' || !['text', 'file', 'image'].includes(m.kind)

function drawMessage(m) {
  if (m.kind === 'text' && m.active) return `<div class="message" id="m${m.id}">${markdown(m.text, m.role === 'user')}</div>`
  if (m.kind === 'image') return `<div class="message" id="m${m.id}"><a class="picture" href="api/image/${m.id}" target="_blank"><img src="api/image/${m.id}" loading="lazy" alt="Image in this message, opens in full"></a></div>`
  if (m.kind === 'file' && !m.text.trim().includes('\n')) return `<div class="message" id="m${m.id}"><p class="file">${escape(m.text.trim())}</p></div>`
  const first = m.text.trim().split('\n', 1)[0].slice(0, 120)
  const label = m.kind === 'text' ? ROLES[m.role] ?? m.role : m.kind
  return `<div class="message" id="m${m.id}"><details data-id="${m.id}"><summary>${label}: ${escape(first)}</summary></details></div>`
}

function drawExtras(messages) {
  const count = (kind) => messages.filter((m) => (m.active ? m.kind : 'rewound') === kind).length
  const label = [['tool', 'tool step'], ['thinking', 'thought'], ['image', 'image'], ['file', 'file'], ['context', 'system note'], ['rewound', 'rewound part']]
    .filter(([kind]) => count(kind)).map(([kind, word]) => plural(count(kind), word)).join(', ')
  return `<details class="extras"><summary>${label}</summary>${messages.map(drawMessage).join('')}</details>`
}

function drawTurns(messages) {
  const turns = []
  for (const m of messages) {
    const extra = isExtra(m)
    const last = turns.at(-1)
    const aside = extra && last?.party !== 'assistant' && (!m.active || m.kind === 'context')
    const party = aside ? 'aside' : extra || m.role !== 'user' ? 'assistant' : 'user'
    if (last?.party !== party) turns.push({ party, blocks: [] })
    const { blocks } = turns.at(-1)
    if (blocks.at(-1)?.extra !== extra) blocks.push({ extra, messages: [] })
    blocks.at(-1).messages.push(m)
  }
  return turns.map(({ party, blocks }) => {
    const heading = party === 'aside' ? '' : `<h3 class="author"><b>${ROLES[party]}</b> ${date(blocks[0].messages[0].created, true)}</h3>`
    return `<section class="turn ${party}${party === 'user' ? ' inverted' : ''}">${heading}${blocks.map((b) => b.extra ? drawExtras(b.messages) : b.messages.map(drawMessage).join('')).join('')}</section>`
  }).join('')
}

const short = (n) => n.toLocaleString('en', { notation: 'compact', maximumFractionDigits: 1 }).replace('K', 'k')

function drawSummary({ messages, turns, usage }) {
  if (!turns) return ''
  const spoken = messages.filter((m) => m.active && ['text', 'file', 'image'].includes(m.kind) && ['user', 'assistant'].includes(m.role))
  const replies = spoken.filter((m, i) => m.role === 'assistant' && spoken[i - 1]?.role !== 'assistant').length
  const tokens = usage && usage.read + usage.cached + usage.written
  const facts = [
    plural(turns + replies, 'message'),
    tokens && `${short(tokens)} tokens${usage.cached ? ` (${short(usage.cached)} cached)` : ''}`,
    usage?.cost && `$${usage.cost.toFixed(2)}`,
  ]
  return `<footer class="totals" aria-label="Summary">${facts.filter(Boolean).join(' · ')}</footer>`
}

function highlight() {
  if (!CSS.highlights) return
  CSS.highlights.delete('hit')
  const terms = [...state.q.matchAll(/(-?)(?:"([^"]+)"|(\S+))/g)].filter((t) => !t[1]).map((t) => (t[2] ?? t[3]).replace(/[.*+?^${}()|[\]\\"]/g, '\\$&')).filter(Boolean)
  if (!terms.length) return
  const pattern = new RegExp(`(?<![\\p{L}\\p{N}])(?:${terms.join('|')})`, 'giu')
  const walker = document.createTreeWalker($('reader'), NodeFilter.SHOW_TEXT)
  const ranges = []
  while (walker.nextNode() && ranges.length < 5000) {
    for (const found of walker.currentNode.data.matchAll(pattern)) {
      const range = new Range()
      range.setStart(walker.currentNode, found.index)
      range.setEnd(walker.currentNode, found.index + found[0].length)
      ranges.push(range)
    }
  }
  CSS.highlights.set('hit', new Highlight(...ranges))
}

async function open(id, focus) {
  const c = await get(`api/conversation/${id}?${new URLSearchParams({ q: state.q, all: state.all })}`)
  if (location.hash !== `#/c/${id}`) return
  const hits = new Set(c.hits)
  const tags = ['provider', 'model', 'project'].filter((key) => c[key]).map((key) => `<button class="tag" data-key="${key}" data-value="${escape(c[key])}" title="Filter on ${escape(c[key])}">${logo(FACETS[key].logo?.(c[key]))}${escape(FACETS[key].name(c[key]))}</button>`).join('')
  $('reader').innerHTML = `<div class="titlebar"><h2 id="title" class="title truncate" tabindex="-1" title="${escape(c.title)}">${escape(c.title)}</h2><button class="close" aria-label="Close conversation" title="Close"><span class="cross"></span></button></div>
    <div class="meta" role="group" aria-label="Filter on this conversation"><time>${date(c.created, true)}</time>${tags}</div>
    ${hits.size ? `<div class="hits"><button data-jump aria-keyshortcuts="n">Next hit</button><button data-jump="back" aria-keyshortcuts="p">Previous hit</button><span id="hit"></span></div>` : ''}
    <div class="turns">${drawTurns(c.messages)}</div>${drawSummary(c)}`
  $('reader').querySelectorAll('details[data-id]').forEach((d) => d.addEventListener('toggle', async () => {
    if (d.querySelector('pre')) return
    const pre = document.createElement('pre')
    d.append(pre)
    pre.textContent = await get(`api/message/${d.dataset.id}`).then(({ text }) => text, (error) => error.message)
    highlight()
  }))
  highlight()
  drawTags()
  $('reader').hits = c.hits ?? []
  $('reader').at = -1
  $('reader').tabIndex = 0
  document.title = `${c.title} - fiche`
  if (narrow.matches && !document.body.classList.contains('is-reading')) kept = scroller().scrollTop
  document.body.classList.add('is-reading')
  const page = narrow.matches ? scroller() : $('reader')
  page.scrollTop = c.turns ? page.scrollHeight : 0
  if (hits.size) jump(1)
  if (focus) $('title').focus({ preventScroll: true })
}

function jump(step, focus) {
  const { hits, at } = $('reader')
  if (!hits?.length) return
  const next = (at + step + hits.length) % hits.length
  $('reader').at = next
  const target = document.getElementById(`m${hits[next]}`)
  for (const details of [target?.closest('.extras'), target?.querySelector('details')]) if (details) details.open = true
  $('hit').textContent = `${next + 1} of ${hits.length}`
  target?.scrollIntoView({ block: 'start' })
  if (!focus || !target) return
  target.tabIndex = -1
  target.focus({ preventScroll: true })
  say(`Hit ${next + 1} of ${hits.length}`)
}

async function loadMeta() {
  const { models: known, months: all, status, problems, empty } = await get('api/meta')
  range = all
  models = known
  scanned ||= status.running
  const line = (text) => `<p class="entry">${escape(text)}</p>`
  const list = (text, paths) => paths.length ? `<details><summary>${text}</summary><pre>${escape(paths.join('\n'))}</pre></details>` : ''
  const result = status.total ? `Scan finished: read ${plural(status.total, 'file')}, ${plural(status.added, 'conversation')} added or updated.` : 'Scan finished, nothing new.'
  if (status.running && status.total) $('dock-count').textContent = $('count').textContent = `Reading ${Math.min(status.done + 1, status.total)} of ${status.total}`
  $('status').innerHTML = refused.map(line).join('')
    + (status.running ? line(status.file ? `Reading ${status.done + 1} of ${status.total}: ${status.file}` : 'Scanning') : status.error ? line(status.error) : scanned ? line(result) : '')
    + list(plural(problems.length, 'problem'), problems)
    + (scanned && !status.running ? list(`${plural(empty.length, 'file')} skipped, no conversations inside`, empty) : '')
  return status.running
}

async function poll(report) {
  if (polling) return
  polling = true
  try {
    await loadMeta()
    await search()
    const running = await loadMeta()
    if (running) say('Importing')
    while (await loadMeta()) await new Promise((done) => setTimeout(done, 1000))
    await search()
    if (running || report) say($('status').querySelector('.entry').textContent)
  } finally {
    polling = false
  }
}

async function post(path, body) {
  const response = await fetch(path, { method: 'POST', body, headers: { 'X-Fiche': '1' } })
  if (!response.ok) throw new Error((await response.json()).error)
}

async function upload(files) {
  refused = []
  for (const file of files) {
    $('status').innerHTML = `<p class="entry">Uploading ${escape(file.name)}</p>`
    say(`Uploading ${file.name}`)
    try {
      if (!/\.(zip|json|jsonl|jsonl\.zst)$/i.test(file.name)) throw new Error('expected a .zip, .json, .jsonl or .jsonl.zst file')
      await post(`api/import?${new URLSearchParams({ name: file.name })}`, file)
    } catch (error) {
      refused.push(`${file.name}: ${error.message}`)
    }
  }
  await rescan()
}

async function rescan() {
  $('status').innerHTML = '<p class="entry">Scanning</p>'
  await post('api/scan')
  scanned = true
  setTimeout(() => poll(true), 300)
}

function route(event) {
  const [, view, id] = location.hash.split('/')
  const page = view === 'import' ? view : 'archive'
  for (const section of ['archive', 'import']) $(section).hidden = section !== page
  mark($('import-link'), page === 'import')
  $('import-link').hash = page === 'import' ? '#/' : '#/import'
  $('import-link').title = page === 'import' ? 'Back to archive' : 'Import'
  $('import-link').setAttribute('aria-label', $('import-link').title)
  document.title = page === 'import' ? 'Import - fiche' : 'fiche'
  if (page === 'import' && event) $('import').focus()
  if (view === 'c') opened = location.hash
  if (view === 'c') open(id, Boolean(event)).catch((error) => {
    $('reader').innerHTML = `<p class="meta">${escape(error.message)}</p>`
    say(error.message)
  })
  else if (document.body.classList.contains('is-reading')) {
    document.body.classList.remove('is-reading')
    if (narrow.matches) scroller().scrollTop = kept
    if (page === 'archive') focusOpened()
  }
  if (page === 'archive' && !view) {
    $('reader').innerHTML = ''
    $('reader').removeAttribute('tabindex')
  }
  current()
  follow()
}

function change(values) {
  Object.assign(state, values)
  if (!state.q) state.all = ''
  drawFilters()
  return search().catch(fail)
}

const toggle = (key, value) => change({ [key]: state[key].includes(value) ? state[key].filter((v) => v !== value) : [...state[key], value] })

let typing
$('q').addEventListener('input', () => {
  clearTimeout(typing)
  if ($('archive').hidden) location.hash = '#/'
  typing = setTimeout(() => change({ q: $('q').value.trim() }), 150)
})
$('all').addEventListener('change', () => change({ all: $('all').checked ? '1' : '' }))
const LIMITS = { sidebar: [270, 480], results: [240, 1200] }

function measure(handle) {
  const [low, high] = LIMITS[handle.dataset.column]
  const width = $(handle.dataset.column).offsetWidth
  for (const [key, value] of Object.entries({ valuemin: low, valuemax: high, valuenow: width, valuetext: `${width} pixels` })) handle.setAttribute(`aria-${key}`, value)
}

function resize(column, width) {
  const panes = document.querySelector('.panes')
  if (!width) {
    panes.style.removeProperty(`--${column}-width`)
    localStorage.removeItem(`fiche-${column}`)
    return
  }
  const others = column === 'sidebar' ? $('results').offsetWidth : $('sidebar').offsetWidth
  const [low, high] = LIMITS[column]
  const fitted = Math.round(Math.max(low, Math.min(width, high, panes.offsetWidth - others - 320)))
  panes.style.setProperty(`--${column}-width`, `${fitted}px`)
  localStorage.setItem(`fiche-${column}`, fitted)
}

for (const handle of document.querySelectorAll('.handle')) {
  const column = handle.dataset.column
  measure(handle)
  const saved = parseInt(localStorage.getItem(`fiche-${column}`))
  if (saved) document.querySelector('.panes').style.setProperty(`--${column}-width`, `${saved}px`)
  handle.addEventListener('pointerdown', (event) => {
    if (event.button) return
    event.preventDefault()
    const offset = $(column).offsetWidth - event.clientX
    const move = ({ clientX }) => resize(column, clientX + offset)
    handle.setPointerCapture(event.pointerId)
    handle.classList.add('is-dragging')
    handle.addEventListener('pointermove', move)
    handle.addEventListener('lostpointercapture', () => {
      handle.classList.remove('is-dragging')
      handle.removeEventListener('pointermove', move)
    }, { once: true })
  })
  handle.addEventListener('focus', () => measure(handle))
  handle.addEventListener('dblclick', () => resize(column))
  handle.addEventListener('keydown', ({ key }) => {
    if (key === 'Enter') resize(column)
    const step = { ArrowLeft: -16, ArrowRight: 16 }[key]
    if (step) resize(column, $(column).offsetWidth + step)
    measure(handle)
  })
}

function place() {
  $('sidebar').style.setProperty('--sidebar-top', `${$('months').getBoundingClientRect().top}px`)
}

function showFilters(open) {
  if (open === filtering()) return
  if (open) place()
  document.body.classList.toggle('is-filtering', open)
  $('filter-toggle').setAttribute('aria-expanded', open)
  document.querySelectorAll('#months, #results').forEach((other) => { other.inert = open })
  const target = open ? document.querySelector('.tabs [aria-pressed=true]') : $('filter-toggle')
  target.focus({ preventScroll: true })
}

$('filter-toggle').addEventListener('click', () => showFilters(!filtering()))
$('sidebar').addEventListener('keydown', ({ key }) => { if (key === 'Escape') showFilters(false) })
$('months').addEventListener('click', ({ target }) => {
  const m = target.closest('[data-month]')?.dataset.month
  if (m) jumpTo(m).catch(fail)
})

function toggleMaker(maker) {
  const values = madeBy(maker)
  const others = state.model.filter((value) => !values.includes(value))
  change({ model: whole(maker) ? others : [...others, ...values] })
}

async function browse(next) {
  localStorage.setItem('fiche-facet', facet = next)
  document.querySelectorAll('[data-tab]').forEach((b) => b.setAttribute('aria-pressed', b.dataset.tab === facet))
  const ticket = latest
  const data = await get(`api/search?${query({ by: next, limit: '0' })}`)
  if (ticket !== latest || next !== facet) return
  facets = data.facets
  listed = next
  drawFilters()
  $('options').scrollTop = 0
  follow()
}

document.querySelector('.tabs').innerHTML = Object.entries(FACETS).map(([key, { label }]) => `<button class="tab" data-tab="${key}">${label}</button>`).join('')
$('sidebar').addEventListener('click', ({ target }) => {
  const picked = target.closest('button')?.dataset ?? {}
  if (picked.month) jumpTo(picked.month).catch(fail)
  if (picked.value) toggle(listed, picked.value)
  if (picked.maker) toggleMaker(picked.maker)
  if (picked.tab) browse(picked.tab).catch(fail)
})
new ResizeObserver(() => $('archive').style.setProperty('--dock-height', `${$('dock').offsetHeight}px`)).observe($('dock'))
const placeChips = () => narrow.matches ? $('filter-toggle').after($('chips')) : $('sidebar').append($('chips'))
placeChips()
$('chips').addEventListener('click', (event) => {
  event.stopPropagation()
  const picked = event.target.closest('button')?.dataset
  if (!picked) return
  if (picked.key === 'all') change({ all: '' })
  else if (picked.key === 'maker') toggleMaker(picked.value)
  else if (picked.key) toggle(picked.key, picked.value)
  else change({ all: '', ...Object.fromEntries(Object.keys(FACETS).map((key) => [key, []])) })
})
narrow.addEventListener('change', () => { placeChips(); showFilters(false); follow() })
document.addEventListener('scroll', ({ target }) => {
  if (target !== scroller()) return
  follow()
}, true)
for (const type of ['wheel', 'touchmove', 'pointerdown', 'keydown']) $('results').addEventListener(type, () => { pinned = '' }, { passive: true })
$('reader').addEventListener('click', ({ target }) => {
  if (target.closest('.close')) location.hash = '#/'
  const tag = target.closest('.meta button')
  if (tag) {
    toggle(tag.dataset.key, tag.dataset.value)
    if (narrow.matches) location.hash = '#/'
  }
  if (target.matches('[data-jump]')) jump(target.dataset.jump ? -1 : 1)
})
$('scan').addEventListener('click', () => rescan().catch((error) => { $('status').innerHTML = `<p class="entry">${escape(error.message)}</p>` }))
$('files').addEventListener('change', () => upload([...$('files').files]).catch(fail))
for (const type of ['dragover', 'dragleave', 'drop']) {
  $('dropzone').addEventListener(type, (event) => {
    event.preventDefault()
    $('dropzone').classList.toggle('is-over', type === 'dragover')
    if (type === 'drop') upload([...event.dataTransfer.files]).catch(fail)
  })
}
rove($('options'), 'button')
rove($('months'), 'button')
addEventListener('keydown', ({ key }) => { if (/^(Tab|Arrow|Home|End)/.test(key)) document.body.classList.add('is-keyboard') }, true)
addEventListener('pointerdown', () => document.body.classList.remove('is-keyboard'), true)
rove($('results'), 'a')
$('skip-link').addEventListener('click', (event) => {
  event.preventDefault()
  $('results').querySelector('a[tabindex="0"]')?.focus()
})
$('q').addEventListener('keydown', (event) => {
  if (event.key !== 'ArrowDown') return
  event.preventDefault()
  $('results').querySelector('a')?.focus()
})
$('reader').addEventListener('keydown', (event) => {
  if (event.altKey || event.ctrlKey || event.metaKey) return
  if (event.key === 'n') jump(1, true)
  if (event.key === 'p') jump(-1, true)
  if (event.key !== 'Escape') return
  if (narrow.matches) location.hash = '#/'
  else focusOpened()
})
addEventListener('keydown', (event) => {
  if (event.key !== '/' || event.altKey || event.ctrlKey || event.metaKey || event.target.matches('input:not([type=checkbox])')) return
  if (narrow.matches && document.body.classList.contains('is-reading')) return
  event.preventDefault()
  $('q').focus()
  $('q').select()
})
addEventListener('hashchange', route)
route()
poll()
