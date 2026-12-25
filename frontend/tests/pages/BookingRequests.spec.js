/**
 * The reception's page of booking requests, and the signal on the other pages.
 *
 * What is defended: waiting requests come first with the minutes the server counted; a yes at
 * another price needs a second yes; a room that has gone, an hour past and a guest who gave up
 * are said in words; the count and the signal follow the active property, are asked for by
 * themselves every half minute, only for those who may answer, and only at a property a
 * caller can reach: elsewhere no screen changes.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { bookingRequests } from '@/stores/bookingRequests'
import { property } from '@/stores/property'
import { setLocale } from '@/utils/i18n'

import { flush, mountOperational, resetStores, stubProperty, stubSession, testRouter } from '../helpers'

const { board, pending, actions } = vi.hoisted(() => {
  const action = () => ({ submit: vi.fn() })

  return {
    board: { data: null, loading: false, error: null, fetch: vi.fn() },
    pending: { fetch: vi.fn() },
    actions: { confirm: action(), decline: action(), release: action(), setCallOnly: action(), closeMessage: action() },
  }
})

vi.mock('@/resources/bookingRequests', async (importOriginal) => ({
  ...(await importOriginal()),
  bookingRequestBoardResource: () => board,
  pendingBookingRequestsResource: () => pending,
  bookingRequestActions: () => actions,
}))

const { playChime } = vi.hoisted(() => ({ playChime: vi.fn().mockResolvedValue(true) }))
vi.mock('@/utils/chime', () => ({ playChime }))

const { default: BookingRequests } = await import('@/pages/BookingRequests.vue')
const { default: BookingRequestSignal } = await import('@/components/BookingRequestSignal.vue')
const { default: AppSidebar } = await import('@/components/AppSidebar.vue')

const MOMENT = {
  name: 'ROW-1',
  code: 'K7M4X',
  state: 'waiting',
  kind: 'moment',
  day: '2026-08-08',
  start: '18:00',
  end: '20:00',
  ends_next_day: 0,
  nights: 0,
  room_label: 'Deluxe',
  guest_name: null,
  number: '+15550001111',
  total: 40,
  currency: 'QAR',
  answer_due_by: '2026-08-08T17:10:00+03:00',
  minutes_left: 9,
}

const NIGHTS = {
  ...MOMENT,
  name: 'ROW-2',
  code: 'P9RTC',
  kind: 'night',
  nights: 2,
  start: '14:00',
  end: '12:00',
  guest_name: 'Marie Test',
  number: '+15550002222',
  total: 200,
  answer_due_by: '2026-08-08T19:30:00+03:00',
  minutes_left: 149,
}

const LATE = {
  ...MOMENT,
  name: 'ROW-3',
  state: 'confirmed',
  guest_name: 'Paul Test',
  held_until: '2026-08-08T16:30:00+03:00',
  reservation: 'HPMS-RES-2026-00009',
  minutes_left: null,
  minutes_late: 12,
}

function boardData(lists = {}) {
  return { property: 'DOHA01', waiting: [], late: [], messages: [], call_only: [], ...lists }
}

function pendingData(newest, count = 1) {
  return { property: 'DOHA01', count, newest }
}

function button(wrapper, text) {
  return wrapper.findAll('button').find((candidate) => candidate.text().trim() === text)
}

async function open(lists) {
  board.data = boardData(lists)
  const wrapper = await mountOperational(BookingRequests)
  await flush(wrapper)

  return wrapper
}

beforeEach(() => {
  resetStores()
  stubProperty({ shows_booking_requests: 1 })
  stubSession(['Front Office Agent'])
  bookingRequests.stop()
  window.localStorage.clear()
  Object.assign(bookingRequests.state, { seen: [], sound: true })
  playChime.mockClear()
  Object.assign(board, { data: null, loading: false, error: null })
  board.fetch.mockReset().mockResolvedValue(null)
  pending.fetch.mockReset().mockResolvedValue(pendingData(null, 0))
  for (const action of Object.values(actions)) action.submit.mockReset().mockResolvedValue({})
})

afterEach(() => vi.useRealTimers())

describe('the page of booking requests', () => {
  it('lists the waiting requests first, with who, when, the price and the minutes left', async () => {
    const wrapper = await open({ waiting: [MOMENT, NIGHTS], late: [LATE] })

    expect(wrapper.findAll('section').map((section) => section.attributes('data-list'))).toEqual(['waiting', 'late'])
    const [moment, nights] = wrapper.findAll('[data-list="waiting"] li').map((item) => item.text())
    expect(moment).toContain('No name given')
    expect(moment).toContain('from 18:00 to 20:00')
    expect(moment).toContain('9 minutes left to answer')
    expect(moment).toContain('K7M4X')
    expect(nights).toContain('Marie Test')
    expect(nights).toContain('2 nights')
    // more than an hour away, the hour says more than the minutes
    expect(nights).toContain('Answer before 19:30')
    expect(wrapper.find('a[href="tel:+15550001111"]').exists()).toBe(true)
  })

  it('says so when nothing waits, and shows no empty section', async () => {
    const wrapper = await open()

    expect(wrapper.text()).toContain('No request is waiting.')
    expect(wrapper.findAll('section')).toHaveLength(1)
  })

  it('confirms, says it, and asks for the lists and the count again', async () => {
    actions.confirm.submit.mockResolvedValue({ state: 'confirmed', reservation: 'HPMS-RES-2026-00010' })
    const wrapper = await open({ waiting: [MOMENT] })
    board.fetch.mockClear()
    pending.fetch.mockClear()

    await button(wrapper, 'Confirm').trigger('click')
    await flush(wrapper)

    expect(actions.confirm.submit).toHaveBeenCalledWith({ request: 'ROW-1' })
    expect(wrapper.text()).toContain('The reservation is confirmed.')
    expect(wrapper.find('a[href="/reservations/HPMS-RES-2026-00010"]').exists()).toBe(true)
    expect(board.fetch).toHaveBeenCalledWith({ property: 'DOHA01' })
    expect(pending.fetch).toHaveBeenCalledWith({ property: 'DOHA01' })
  })

  it('asks for a second yes when the price has changed', async () => {
    actions.confirm.submit.mockResolvedValueOnce({ error: 'price_changed', total: 50, shown_total: 40, currency: 'QAR' })
    const wrapper = await open({ waiting: [MOMENT] })

    await button(wrapper, 'Confirm').trigger('click')
    await flush(wrapper)
    expect(wrapper.text()).toMatch(/The guest was shown QAR\s40\.00 and the price is now QAR\s50\.00\./)
    expect(wrapper.text()).not.toContain('The reservation is confirmed.')

    const again = wrapper.findAll('button').find((candidate) => candidate.text().startsWith('Confirm at'))
    await again.trigger('click')
    await flush(wrapper)
    expect(actions.confirm.submit).toHaveBeenLastCalledWith({ request: 'ROW-1', accepted_total: 50 })
  })

  it.each([
    [{ error: 'none_free', state: 'declined' }, 'No room of this kind is free any more.'],
    [{ error: 'expired', state: 'expired' }, 'It is too late to answer this request.'],
    [{ error: 'already_answered', state: 'cancelled' }, 'The guest has cancelled this request.'],
    [{ error: 'already_answered', state: 'confirmed' }, 'This request already has its answer.'],
    [{ error: 'closed' }, 'The hotel no longer sells this stay.'],
  ])('says in words what stopped a yes: %o', async (answer, words) => {
    actions.confirm.submit.mockResolvedValue(answer)
    const wrapper = await open({ waiting: [MOMENT] })

    await button(wrapper, 'Confirm').trigger('click')
    await flush(wrapper)

    expect(wrapper.find('[role="status"]').text()).toContain(words)
  })

  it('shows a refusal of the server where the answer would be', async () => {
    actions.decline.submit.mockRejectedValue({ exc_type: 'PermissionError', messages: ['Not for you'] })
    const wrapper = await open({ waiting: [MOMENT] })

    await button(wrapper, 'Decline').trigger('click')
    await flush(wrapper)

    expect(wrapper.find('[role="status"]').text()).toContain('Not for you')
    expect(button(wrapper, 'Decline').attributes('disabled')).toBeUndefined()
  })

  it('releases the room of a late guest in one tap', async () => {
    actions.release.submit.mockResolvedValue({ state: 'released' })
    const wrapper = await open({ late: [LATE] })

    expect(wrapper.find('[data-list="late"]').text()).toContain('Room held until 16:30, 08 Aug')
    await button(wrapper, 'Release the room').trigger('click')
    await flush(wrapper)

    expect(actions.release.submit).toHaveBeenCalledWith({ request: 'ROW-3' })
    expect(wrapper.text()).toContain('The room is free again.')
  })

  it('shows messages, and sends a number to the telephone and back', async () => {
    const message = { name: 'MSG-1', number: '+15550003333', message: 'Is there parking?', received_at: '2026-08-08T16:00:00+03:00' }
    const wrapper = await open({ messages: [message], call_only: [{ name: 'ROW-9', number: '+15550004444' }] })

    expect(wrapper.find('[data-list="messages"]').text()).toContain('Is there parking?')
    await button(wrapper, 'Accept only calls').trigger('click')
    await flush(wrapper)
    expect(actions.setCallOnly.submit).toHaveBeenCalledWith({ request: 'MSG-1', call_only: 1 })

    await button(wrapper, 'Accept requests again').trigger('click')
    await flush(wrapper)
    expect(actions.setCallOnly.submit).toHaveBeenLastCalledWith({ request: 'ROW-9', call_only: 0 })

    await button(wrapper, 'Done').trigger('click')
    await flush(wrapper)
    expect(actions.closeMessage.submit).toHaveBeenCalledWith({ request: 'MSG-1' })
  })

  it('says why a number must call when it left rooms empty', async () => {
    const wrapper = await open({
      call_only: [
        { name: 'ROW-8', number: '+15550005555', unclaimed: 0 },
        { name: 'ROW-9', number: '+15550004444', unclaimed: 2 },
      ],
    })
    const [marked, empty] = wrapper.findAll('[data-list="call-only"] li').map((item) => item.text())

    expect(marked).not.toContain('Did not come')
    expect(empty).toContain('Did not come for 2 confirmed rooms in the last 90 days.')
  })

  it('never shows the requests of the property left a moment ago', async () => {
    board.data = { ...boardData({ waiting: [MOMENT] }), property: 'OTHER' }
    const wrapper = await mountOperational(BookingRequests)

    expect(wrapper.text()).not.toContain('K7M4X')
  })

  it('speaks French, in the words of a reception', async () => {
    setLocale('fr')
    const wrapper = await open({ waiting: [MOMENT, { ...NIGHTS, minutes_left: 1 }] })

    for (const words of ['À confirmer ou à refuser', 'de 18:00 à 20:00', '9 minutes pour répondre', '1 minute pour répondre', '2 nuits', 'Refuser']) {
      expect(wrapper.text()).toContain(words)
    }
  })
})

describe('the signal and the count', () => {
  async function shell(path = '/') {
    const router = testRouter()
    const wrapper = await mountOperational(BookingRequestSignal, { router })
    if (path !== '/') await router.push(path)
    await flush(wrapper)

    return { wrapper, router }
  }

  const signal = (wrapper) => wrapper.find('[data-booking-request-signal]')

  it('says a request has arrived, with the minutes left, and leads to it', async () => {
    pending.fetch.mockResolvedValue(pendingData(MOMENT))
    const { wrapper, router } = await shell()

    expect(signal(wrapper).text()).toContain('New booking request')
    expect(signal(wrapper).text()).toContain('Deluxe')
    expect(signal(wrapper).text()).toContain('9 minutes left to answer')

    await button(wrapper, 'See the requests').trigger('click')
    await flush(wrapper)
    expect(router.currentRoute.value.name).toBe('BookingRequests')
    expect(signal(wrapper).exists()).toBe(false)
  })

  it('stays closed for the request it was closed on, and opens for the next', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    pending.fetch.mockResolvedValue(pendingData(MOMENT))
    const { wrapper } = await shell()

    await wrapper.find('button[aria-label="Close"]').trigger('click')
    expect(signal(wrapper).exists()).toBe(false)

    vi.advanceTimersByTime(30_000)
    await flush(wrapper)
    expect(pending.fetch).toHaveBeenCalledTimes(2)
    expect(signal(wrapper).exists()).toBe(false)

    pending.fetch.mockResolvedValue(pendingData(NIGHTS, 2))
    vi.advanceTimersByTime(30_000)
    await flush(wrapper)
    expect(signal(wrapper).text()).toContain('2 nights')

    // answered by a colleague: nothing left to signal
    pending.fetch.mockResolvedValue(pendingData(null, 0))
    vi.advanceTimersByTime(30_000)
    await flush(wrapper)
    expect(signal(wrapper).exists()).toBe(false)
  })

  it('is not raised again by a request already read on the page', async () => {
    board.fetch.mockImplementation(async () => {
      board.data = boardData({ waiting: [MOMENT] })
    })
    await open({ waiting: [MOMENT] })
    pending.fetch.mockResolvedValue(pendingData(MOMENT))
    const { wrapper } = await shell()

    expect(signal(wrapper).exists()).toBe(false)
  })

  it('asks nothing for those who may not answer', async () => {
    stubSession(['Room Attendant'])
    await shell()

    expect(pending.fetch).not.toHaveBeenCalled()
  })

  it('asks nothing and shows nothing at a property no caller can reach', async () => {
    pending.fetch.mockResolvedValue(pendingData(MOMENT))
    stubProperty({ shows_booking_requests: 0 })
    const { wrapper } = await shell()
    expect(pending.fetch).not.toHaveBeenCalled()
    expect(signal(wrapper).exists()).toBe(false)

    stubProperty({ shows_booking_requests: 1 })
    await flush(wrapper)
    expect(signal(wrapper).exists()).toBe(true)

    // and back to the hotel without such a line: the strip goes at once
    stubProperty({ shows_booking_requests: 0 })
    await flush(wrapper)
    expect(signal(wrapper).exists()).toBe(false)
  })

  it('drops an answer about the property just left, and survives one that fails', async () => {
    pending.fetch.mockResolvedValue({ ...pendingData(MOMENT), property: 'OTHER' })
    const { wrapper } = await shell()
    expect(signal(wrapper).exists()).toBe(false)

    pending.fetch.mockRejectedValue(new TypeError('offline'))
    await expect(bookingRequests.refresh()).resolves.toBeUndefined()
  })

  it('asks again when the property changes', async () => {
    const { wrapper } = await shell()
    property.state.properties.push({ name: 'OTHER', property_name: 'Other', shows_booking_requests: 1 })
    property.state.active = 'OTHER'
    await flush(wrapper)

    expect(pending.fetch).toHaveBeenLastCalledWith({ property: 'OTHER' })
  })

  it('puts the count in the menu, and no zero', async () => {
    const router = testRouter()
    for (const name of ['Reservations', 'Calendar', 'Availability', 'Kitchen', 'GuestServices']) {
      router.addRoute({ path: `/${name}`, name, component: { template: '<div />' } })
    }
    const wrapper = await mountOperational(AppSidebar, { router })
    const entry = () => wrapper.find('a[href="/requests"]').text()

    expect(entry()).toBe('Requests')
    pending.fetch.mockResolvedValue(pendingData(MOMENT, 3))
    await bookingRequests.refresh()
    await flush(wrapper)
    expect(entry()).toMatch(/^Requests\s*3$/)

    // a hotel without a caller has no such entry in its menu
    stubProperty({ shows_booking_requests: 0 })
    await flush(wrapper)
    expect(wrapper.find('a[href="/requests"]').exists()).toBe(false)
    expect(wrapper.find('a[href="/Reservations"]').exists()).toBe(true)
  })
})

describe('the sound', () => {
  /** A name of its own for each test: what was heard is remembered by the page. */
  let count = 0
  const fresh = () => ({ ...MOMENT, name: `HEARD-${(count += 1)}` })

  async function arrives(row) {
    pending.fetch.mockResolvedValue(pendingData(row))
    await bookingRequests.refresh()
  }

  it('plays once when a request arrives, and again only for another', async () => {
    const first = fresh()
    await arrives(first)
    await arrives(first)
    expect(playChime).toHaveBeenCalledTimes(1)

    await arrives(fresh())
    expect(playChime).toHaveBeenCalledTimes(2)

    // no request, no sound
    await arrives(null)
    expect(playChime).toHaveBeenCalledTimes(2)
  })

  it('stays silent for a request already seen, in this tab or in another', async () => {
    const closed = fresh()
    bookingRequests.markSeen(closed.name)
    await arrives(closed)

    const heardElsewhere = fresh()
    window.localStorage.setItem('hpms:booking-requests-heard', JSON.stringify([heardElsewhere.name]))
    await arrives(heardElsewhere)

    expect(playChime).not.toHaveBeenCalled()
  })

  it('plays for one that arrives while its page is open', async () => {
    const row = fresh()
    board.fetch.mockImplementation(async () => {
      board.data = boardData({ waiting: [row] })
    })
    await open({ waiting: [] })
    await arrives(row)

    expect(playChime).toHaveBeenCalledTimes(1)
  })

  it('is turned off beside the signal, and the browser remembers it', async () => {
    pending.fetch.mockResolvedValue(pendingData(fresh()))
    const wrapper = await mountOperational(BookingRequestSignal)
    await flush(wrapper)
    playChime.mockClear()

    await wrapper.find('button[aria-label="Turn the sound off"]').trigger('click')
    expect(window.localStorage.getItem('hpms:booking-requests-sound')).toBe('false')
    await arrives(fresh())
    expect(playChime).not.toHaveBeenCalled()

    // back on, it is played once so that everybody knows it
    await wrapper.find('button[aria-label="Turn the sound on"]').trigger('click')
    expect(playChime).toHaveBeenCalledTimes(1)
  })
})
