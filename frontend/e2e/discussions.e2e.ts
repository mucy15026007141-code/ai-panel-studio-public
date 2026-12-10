import { expect, test } from '@playwright/test'
import type { APIRequestContext, Page } from '@playwright/test'
import type { DiscussionEvent, DiscussionListItem, DiscussionSnapshot, Summary } from '../src/data/contract'

const discussions = '/api/discussions'
const roomUrl = (id: string) => `/discussions/${id}`
const log = (page: Page) => page.getByRole('log', { name: '现场发言' })
const transcript = (page: Page) => log(page).locator('[data-message-seq]')
const opening = (topic: string) => `现在开始讨论${topic}。请说明各自的建议。`
const summary = (topic: string) => `${topic}已完成讨论。主持人已整理经过核验的观点。`

async function snapshot(request: APIRequestContext, id: string): Promise<DiscussionSnapshot> {
  const response = await request.get(`${discussions}/${id}`)
  expect(response.status()).toBe(200)
  return response.json()
}

async function activeRooms(request: APIRequestContext): Promise<DiscussionListItem[]> {
  const response = await request.get(discussions)
  expect(response.status()).toBe(200)
  return (await response.json()).items
}

async function openCreate(page: Page) {
  await page.goto('/')
  await page.getByRole('main').getByRole('link', { name: '发起讨论' }).click()
  await expect(page.getByRole('heading', { name: '发起讨论' })).toBeVisible()
}

async function draft(page: Page, topic: string, count?: number): Promise<DiscussionSnapshot> {
  await openCreate(page)
  await expect(page.getByRole('button', { name: '生成嘉宾阵容' })).toBeDisabled()
  await expect(page.getByRole('radio', { name: '4', exact: true })).toBeChecked()
  await page.getByLabel('讨论议题').fill(`  ${topic}  `)
  if (count !== undefined) await page.getByRole('radio', { name: String(count), exact: true }).check()
  const response = page.waitForResponse(res =>
    new URL(res.url()).pathname === discussions && res.request().method() === 'POST')
  await page.getByRole('button', { name: '生成嘉宾阵容' }).click()
  const created = await response
  expect(created.status()).toBe(201)
  const state: DiscussionSnapshot = await created.json()
  expect(state).toMatchObject({
    topic, status: 'draft', expert_count: count ?? 4, last_event_id: 0, messages: [],
  })
  await expect(page).toHaveURL(roomUrl(state.id) + '/confirm')
  await expect(page.getByRole('heading', { name: '确认嘉宾阵容' })).toBeVisible()
  await expect(page.getByRole('region', { name: '参会专家' }).getByRole('article')).toHaveCount(count ?? 4)
  return state
}

async function confirm(page: Page, id: string) {
  const response = page.waitForResponse(res =>
    new URL(res.url()).pathname === `${discussions}/${id}/start` && res.request().method() === 'POST')
  await page.getByRole('button', { name: '确认并进入演播厅' }).click()
  expect((await response).status()).toBe(202)
  await expect(page).toHaveURL(roomUrl(id))
}

async function verifyFinal(
  page: Page, request: APIRequestContext, room: DiscussionSnapshot,
  expectedSummary: Summary = { source: 'model', text: summary(room.topic) },
) {
  await expect(page.getByText('已结束', { exact: true })).toBeVisible({ timeout: 26_000 })
  await expect(page.getByRole('region', { name: '主持人总结' })).toContainText(expectedSummary.text)
  const state = await snapshot(request, room.id)
  expect(state).toMatchObject({ status: 'completed', end_reason: 'turn_limit', error: null,
    summary: expectedSummary })
  const count = 2 * room.expert_count + 2
  expect(state.messages).toHaveLength(count)
  expect(state.messages.filter(message => message.kind === 'expert')).toHaveLength(count - 2)
  expect(state.messages.filter(message => message.kind === 'opening')).toHaveLength(1)
  expect(state.messages.filter(message => message.kind === 'follow_up')).toHaveLength(1)
  await expect(transcript(page)).toHaveCount(count)
  const displayed = await transcript(page).evaluateAll(rows => rows.map(row => ({
    seq: Number(row.getAttribute('data-message-seq')), text: row.querySelector('p')?.textContent,
  })))
  expect(displayed.map(message => message.seq)).toEqual(Array.from({ length: count }, (_, index) => index + 1))
  expect(displayed).toEqual(state.messages.map(({ seq, text }) => ({ seq, text })))
  for (const [heading, insights] of [['共识', state.insights.consensus], ['分歧', state.insights.disagreements]] as const) {
    const group = page.getByRole('heading', { name: heading, exact: true }).locator('..')
    expect(insights).toHaveLength(1)
    expect(new Set(insights[0].source_seqs.map(seq => state.messages[seq - 1].guest_id)).size).toBe(2)
    await expect(group).toContainText(insights[0].text)
    await expect(group.getByRole('button', { name: /查看第/ })).toHaveCount(2)
  }
  return state
}

test('默认四位专家，从创建、确认、SSE 发言和要点到总结与刷新', async ({ page, request }, info) => {
  const room = await draft(page, 'E2E 完整业务流程')
  expect((await activeRooms(request)).some(item => item.id === room.id)).toBe(false)
  const opened = page.waitForResponse(res => new URL(res.url()).pathname === `${discussions}/${room.id}/events`)
  await confirm(page, room.id)
  expect((await request.post(`${discussions}/${room.id}/start`)).status()).toBe(200)
  const stream = await opened
  expect(stream.status()).toBe(200)
  expect(stream.headers()['content-type']).toContain('text/event-stream')
  await expect(log(page).getByText(opening(room.topic), { exact: true })).toBeVisible()
  await expect(page.getByText('准备发言', { exact: true })).toBeVisible()
  await expect(page.getByText('发言中', { exact: true }).first()).toBeVisible()
  await expect(page.getByText(`关注${room.topic}的实施条件。`, { exact: true })).toHaveCount(4)
  await expect(page.getByText(`${room.topic}是否一次性开放仍有分歧。`, { exact: true })).toBeVisible()
  await expect(page.getByText('直播中', { exact: true })).toBeVisible()
  const terminal = await verifyFinal(page, request, room)
  expect((await activeRooms(request)).some(item => item.id === room.id)).toBe(false)
  expect((await request.get(`${discussions}/${room.id}/events?after=${terminal.last_event_id}`)).status()).toBe(204)
  const terminalSubscription = page.waitForRequest(
    req => new URL(req.url()).pathname === `${discussions}/${room.id}/events`, { timeout: 1200 },
  ).then(() => true, () => false)
  await page.reload()
  await expect(log(page).getByText(opening(room.topic), { exact: true })).toHaveCount(1)
  await expect(page.getByRole('region', { name: '主持人总结' })).toContainText(summary(room.topic))
  expect(await terminalSubscription).toBe(false)
  await info.attach('完整业务终态', { body: await page.screenshot(), contentType: 'image/png' })
})

test('发布边界拒绝模型内部文本和无效发言，并在直播中发布有证据的要点', async ({ page, request }) => {
  const room = await draft(page, 'E2E 发布边界', 2)
  const privateRoster = 'E2E-PRIVATE-ROSTER'
  const rejectedSpeech = '这条候选发言不符合参与意向。'
  expect(JSON.stringify(room)).not.toContain(privateRoster)
  await expect(page.getByRole('main')).not.toContainText(privateRoster)

  await confirm(page, room.id)
  const firstExpert = `${room.topic}应先记录使用需求。我支持一次性开放。`
  await expect(log(page).getByText(firstExpert, { exact: true }).first()).toBeVisible()
  const insights = page.getByRole('region', { name: '共识与分歧' })
  await expect(insights.getByRole('button', { name: /查看第/ })).toHaveCount(0)
  await expect(insights).toContainText(`${room.topic}是否一次性开放仍有分歧。`)
  await expect(page.getByText('直播中', { exact: true })).toBeVisible()

  const terminal = await verifyFinal(page, request, room)
  const response = await request.get(`${discussions}/${room.id}/events?after=0`)
  expect(response.status()).toBe(200)
  const replay = await response.text()
  const frames = replay.split('\n\n').filter(frame => frame.startsWith('id: '))
  const records = frames.map((frame): DiscussionEvent => {
    const [id, event, data] = frame.split('\n')
    const record = { ...JSON.parse(data.slice(6)), type: event.slice(7) } as DiscussionEvent
    expect(record.event_id).toBe(Number(id.slice(4)))
    return record
  })
  expect(records.map(event => event.event_id)).toEqual(Array.from({ length: terminal.last_event_id }, (_, i) => i + 1))
  expect(records.every(event => event.discussion_id === room.id)).toBe(true)
  const published = records.filter(event => event.type === 'message.created')
  expect(published.map(event => event.payload)).toEqual(terminal.messages)
  const firstInsight = records.find(event => event.type === 'insights.updated')
  expect(firstInsight).toBeDefined()
  const evidence = published.filter(event => event.event_id < firstInsight!.event_id && event.payload.kind === 'expert')
  expect(new Set(evidence.map(event => event.payload.guest_id)).size).toBe(2)
  for (const text of [privateRoster, rejectedSpeech, '"reasoning_content"', '"action"', '"target_seq"']) {
    expect(replay).not.toContain(text)
    expect(JSON.stringify(terminal)).not.toContain(text)
  }
  await expect(log(page)).not.toContainText(rejectedSpeech)
  await page.reload()
  await expect(log(page).getByText(firstExpert, { exact: true }).first()).toBeVisible()
  await expect(page.getByRole('main')).not.toContainText(privateRoster)
  await expect(log(page)).not.toContainText(rejectedSpeech)
})

test('直播中刷新从快照游标续接 SSE，发言不漏不重', async ({ page, request }) => {
  const room = await draft(page, 'E2E 直播刷新')
  await confirm(page, room.id)
  await expect.poll(() => transcript(page).count()).toBeGreaterThan(1)
  const before = await snapshot(request, room.id)
  expect(before.status).toBe('running')
  expect(before.messages.length).toBeGreaterThan(1)

  const path = `${discussions}/${room.id}`
  const reloadedSnapshot = page.waitForResponse(res =>
    new URL(res.url()).pathname === path && res.request().method() === 'GET')
  const reconnectedStream = page.waitForRequest(req => new URL(req.url()).pathname === `${path}/events`)
  await page.reload()
  const response = await reloadedSnapshot
  expect(response.status()).toBe(200)
  const restored: DiscussionSnapshot = await response.json()
  expect(restored.status).toBe('running')
  expect(restored.last_event_id).toBeGreaterThanOrEqual(before.last_event_id)
  const eventUrl = new URL((await reconnectedStream).url())
  expect(eventUrl.searchParams.get('after')).toBe(String(restored.last_event_id))
  await expect(page.getByText('直播中', { exact: true })).toBeVisible()
  for (const { seq, text } of before.messages) {
    await expect(log(page).locator(`[data-message-seq="${seq}"] p`)).toHaveText(text)
  }
  const terminal = await verifyFinal(page, request, room)
  expect(terminal.messages.length).toBeGreaterThan(restored.messages.length)
})

test('总结核验拒绝后展示回退总结，且刷新后保留原文和来源', async ({ page, request }) => {
  const room = await draft(page, 'E2E 回退总结', 2)
  const expected: Summary = {
    source: 'fallback',
    text: `讨论已结束。已核验的共识包括${room.topic}应先记录使用需求。已核验的分歧包括${room.topic}是否一次性开放仍有分歧。`,
  }
  await confirm(page, room.id)
  await verifyFinal(page, request, room, expected)
  const summaryPanel = page.getByRole('region', { name: '主持人总结' })
  await expect(summaryPanel.getByText('自动整理', { exact: true })).toBeVisible()
  await expect(summaryPanel).not.toContainText(summary(room.topic))
  await page.reload()
  await expect(summaryPanel.getByText('自动整理', { exact: true })).toBeVisible()
  await expect(summaryPanel.getByText(expected.text, { exact: true })).toBeVisible()
})

for (const count of [2, 6]) {
  test(`${count} 位专家人数边界在表单、阵容及后端生效`, async ({ page, request }) => {
    const room = await draft(page, `E2E 专家人数 ${count}`, count)
    expect(room.guests.filter(guest => guest.role === 'host')).toHaveLength(1)
    expect(room.guests.filter(guest => guest.role === 'expert')).toHaveLength(count)
    expect((await snapshot(request, room.id)).guests).toEqual(room.guests)
    await confirm(page, room.id)
    await verifyFinal(page, request, room)
  })
}

test('应用和 API 拒绝非法人数、空议题与超过 200 码点的议题', async ({ page, request }) => {
  await openCreate(page)
  await expect(page.getByRole('radio')).toHaveCount(5)
  await page.getByLabel('讨论议题').fill('🧪'.repeat(201))
  await expect(page.getByRole('button', { name: '生成嘉宾阵容' })).toBeDisabled()
  await expect(page.getByText('201 / 200')).toBeVisible()
  for (const [topic, expert_count] of [['超出下限', 1], ['超出上限', 7], ['非整数', 2.5], [' ', 4], ['🧪'.repeat(201), 2]] as const) {
    const response = await request.post(discussions, { data: { topic, expert_count } })
    expect(response.status()).toBe(422)
    expect(await response.json()).toMatchObject({ error: { code: 'INVALID_INPUT' } })
  }
})

test('新观察者从大厅加入已有发言，离开只关闭自己的连接', async ({ page, browser, request }) => {
  const room = await draft(page, 'E2E 观察者加入', 2)
  await confirm(page, room.id)
  await expect(log(page).getByText(opening(room.topic), { exact: true })).toBeVisible()
  const observer = await browser.newContext({ baseURL: new URL(page.url()).origin })
  try {
    const watching = await observer.newPage()
    await watching.goto('/')
    const link = watching.getByRole('link', { name: new RegExp(room.topic) })
    await expect(link).toBeVisible()
    await link.click()
    await expect(watching).toHaveURL(roomUrl(room.id))
    await expect(log(watching).getByText(opening(room.topic), { exact: true })).toHaveCount(1)
    await expect(watching.getByText('已结束', { exact: true })).toHaveCount(0)
  } finally {
    await observer.close()
  }
  await verifyFinal(page, request, room)
})

test('并行两场讨论的列表、SSE、公开发言与要点不串场', async ({ page, context, request }) => {
  const other = await context.newPage()
  const [a, b] = await Promise.all([draft(page, 'E2E 并行甲', 2), draft(other, 'E2E 并行乙', 2)])
  await Promise.all([confirm(page, a.id), confirm(other, b.id)])
  const active = (await activeRooms(request)).map(room => room.id)
  expect(active).toEqual(expect.arrayContaining([a.id, b.id]))
  for (const [view, owned, foreign] of [[page, a, b], [other, b, a]] as const) {
    await expect(view.getByRole('heading', { name: owned.topic, exact: true })).toBeVisible()
    await expect(log(view).getByText(opening(owned.topic), { exact: true })).toBeVisible()
    await expect(log(view)).not.toContainText(foreign.topic)
  }
  await Promise.all([verifyFinal(page, request, a), verifyFinal(other, request, b)])
  await expect(page.getByRole('main')).not.toContainText(b.topic)
  await expect(other.getByRole('main')).not.toContainText(a.topic)
  await page.getByRole('link', { name: '返回大厅' }).click()
  await page.goto(roomUrl(b.id))
  await expect(page.getByRole('main')).not.toContainText(a.topic)
  await expect(log(page).getByText(opening(b.topic), { exact: true })).toHaveCount(1)
})

test('SSE 传输实际断开后携带 Last-Event-ID 补发并收敛到快照', async ({ page, request }, info) => {
  const room = await draft(page, 'E2E 断线重连', 2)
  const resumed = page.waitForRequest(async req =>
    new URL(req.url()).pathname === `${discussions}/${room.id}/events` &&
    await req.headerValue('last-event-id') !== null,
  )
  await confirm(page, room.id)
  const notice = page.getByText('实时连接已断开，正在重连…', { exact: true })
  await expect(notice).toBeVisible()
  await info.attach('SSE 断开提示', { body: await page.screenshot(), contentType: 'image/png' })
  const requestAfterCut = await resumed
  expect(await requestAfterCut.headerValue('last-event-id')).toBe('2')
  expect(new URL(requestAfterCut.url()).searchParams.get('after')).toBe('1')
  await expect(notice).toBeHidden()
  await verifyFinal(page, request, room)
  await expect(log(page).getByText(opening(room.topic), { exact: true })).toHaveCount(1)
})

test('请求失败时保留输入并显示公开错误，未知房间支持重试', async ({ page }) => {
  await openCreate(page)
  await page.getByLabel('讨论议题').fill('E2E 创建失败')
  await page.getByRole('button', { name: '生成嘉宾阵容' }).click()
  await expect(page.getByRole('alert')).toHaveText('嘉宾生成失败，请稍后重试。')
  await expect(page.getByLabel('讨论议题')).toHaveValue('E2E 创建失败')
  await expect(page.getByRole('button', { name: '生成嘉宾阵容' })).toBeEnabled()
  await page.goto(roomUrl('00000000-0000-4000-8000-000000000001'))
  await expect(page.getByText('找不到指定的讨论。')).toBeVisible()
  const retried = page.waitForResponse(res => new URL(res.url()).pathname.endsWith('00000000-0000-4000-8000-000000000001'))
  await page.getByRole('button', { name: '重试' }).click()
  expect((await retried).status()).toBe(404)
  await expect(page.getByText('找不到指定的讨论。')).toBeVisible()
})

test('主持人开场失败时展示终态，刷新后不再提示等待开场', async ({ page, request }) => {
  const room = await draft(page, 'E2E 开场失败', 2)
  await confirm(page, room.id)
  await expect(log(page).getByText('等待主持人开场…', { exact: true })).toBeVisible()
  await expect(page.getByText('讨论中断', { exact: true })).toBeVisible()
  await expect(page.getByRole('alert')).toHaveText('讨论的模型处理失败，已保留已提交的内容。')
  await expect(log(page)).toHaveText('讨论已中断，暂无已提交发言。')
  expect(await snapshot(request, room.id)).toMatchObject({ status: 'failed', messages: [], error: { code: 'MODEL_ERROR' } })
  await page.reload()
  await expect(log(page)).toHaveText('讨论已中断，暂无已提交发言。')
})

test('开场后的模型失败保留已提交发言，并移出大厅', async ({ page, request }) => {
  const room = await draft(page, 'E2E 开场后失败', 2)
  await confirm(page, room.id)
  await expect(page.getByText('讨论中断', { exact: true })).toBeVisible()
  await expect(log(page).getByText(opening(room.topic), { exact: true })).toHaveCount(1)
  await expect(page.getByRole('alert')).toHaveText('讨论的模型处理失败，已保留已提交的内容。')
  expect((await activeRooms(request)).some(item => item.id === room.id)).toBe(false)
  expect((await snapshot(request, room.id)).messages.map(message => message.text)).toEqual([opening(room.topic)])
})

test('390、1440、2560 像素下演播厅布局与移动端引用跳转', async ({ page, request }, info) => {
  const room = await draft(page, 'E2E 响应式演播厅', 2)
  await confirm(page, room.id)
  await verifyFinal(page, request, room)
  const panels = ['嘉宾阵容', '现场 Transcript', '共识与分歧']
  for (const [width, height] of [[390, 844], [1440, 900], [2560, 1080]]) {
    await test.step(`CSS 视口 ${width} × ${height}`, async () => {
      await page.setViewportSize({ width, height })
      expect(await page.evaluate(() => ({
        width: innerWidth, overflow: document.documentElement.scrollWidth > innerWidth,
      }))).toEqual({ width, overflow: false })
      if (width === 390) {
        await expect(page.getByRole('group', { name: '演播厅分区' })).toBeVisible()
        await expect(page.getByRole('region', { name: panels[0] })).toBeHidden()
        await expect(page.getByRole('region', { name: panels[1] })).toBeVisible()
        await page.getByRole('button', { name: '嘉宾阵容', exact: true }).click()
        await expect(page.getByRole('region', { name: panels[0] })).toBeVisible()
        await expect(page.getByRole('region', { name: panels[1] })).toBeHidden()
        await page.getByRole('button', { name: '讨论要点', exact: true }).click()
        await expect(page.getByRole('region', { name: panels[2] })).toBeVisible()
        await page.getByRole('region', { name: panels[2] }).getByRole('button', { name: /查看第 2 条发言/ }).first().click()
        await expect(page.locator('[data-message-seq="2"]')).toBeFocused()
      } else {
        await expect(page.getByRole('group', { name: '演播厅分区' })).toBeHidden()
        const boxes = await Promise.all(panels.map(name => page.getByRole('region', { name }).boundingBox()))
        expect(boxes.every(box => box && box.width > 0)).toBe(true)
        const [left, center, right] = boxes.map(box => box!)
        expect(left.x + left.width).toBeLessThanOrEqual(center.x)
        expect(center.x + center.width).toBeLessThanOrEqual(right.x)
        expect(center.width).toBeGreaterThan(left.width)
        expect(center.width).toBeGreaterThan(right.width)
      }
      await info.attach(`演播厅 ${width}`, { body: await page.screenshot(), contentType: 'image/png' })
    })
  }
})
