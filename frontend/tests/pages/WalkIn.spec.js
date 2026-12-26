/**
 * The walk-in wizard with a rate plan sold by the block of hours.
 *
 * Choosing such a plan keeps the room already chosen, takes the arrival time from the
 * property's clock, and sends a departure on the business date. The day of the hours is the
 * server's answer, and the next guest's hours are not the last one's.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { formatDate } from '@/utils/format'

import en from '@/locales/en.json'

import { flush, mountOperational, resetStores, stubProperty, stubSession } from '../helpers'

const { res } = vi.hoisted(() => ({ res: {} }))

vi.mock('@/resources', async (importOriginal) => ({ ...(await importOriginal()), listResource: () => res.plans }))
vi.mock('@/resources/availability', () => ({
  availabilitySearchResource: () => res.search,
  assignableRoomsResource: () => res.assignable,
}))
vi.mock('@/resources/guests', async (importOriginal) => ({
  ...(await importOriginal()),
  searchGuestsResource: () => res.guests,
  getGuestResource: () => res.guest,
}))
vi.mock('@/resources/reservations', async (importOriginal) => ({
  ...(await importOriginal()),
  quoteResource: () => res.quote,
}))
vi.mock('@/resources/walkIn', () => ({
  walkInContextResource: () => res.context,
  createWalkInResource: () => res.create,
}))

const { reactive } = await import('vue')
const { default: WalkIn } = await import('@/pages/WalkIn.vue')

const BUSINESS_DATE = '2026-08-08'

/** A resource whose fetch answers with `answer`, and whose reset empties it. */
function resource(answer) {
  const it = reactive({ data: null, loading: false, error: null })
  it.fetch = vi.fn(async () => (it.data = answer))
  it.submit = vi.fn(async () => (it.data = answer))
  it.reset = vi.fn(() => (it.data = null))
  it.reload = vi.fn()
  return it
}

/** The form control with this label. */
function field(wrapper, label) {
  return wrapper.findAllComponents({ name: 'FormControl' }).find((control) => control.props('label') === label)
}

async function press(wrapper, text) {
  await wrapper.findAll('button').find((b) => b.text() === text).trigger('click')
  await flush()
}

/** From the room step: the type, the room and the plan sold by two hours. */
async function chooseTwoHours(wrapper) {
  await flush()
  await wrapper.findAll('button').find((b) => b.text().includes('Standard')).trigger('click')
  await flush()
  field(wrapper, 'Select a room').vm.$emit('update:modelValue', 'ROOM-101')
  field(wrapper, 'Rate plan').vm.$emit('update:modelValue', 'BLOCK')
  await flush()
}

beforeEach(() => {
  resetStores()
  stubProperty({ time_zone: 'America/Port-au-Prince' })
  stubSession(['Front Desk Agent'])
  vi.useFakeTimers({ toFake: ['Date'], now: new Date('2026-08-08T19:05:00Z') })
  res.context = resource({ business_date: BUSINESS_DATE, default_departure_date: '2026-08-09', currency: 'HTG' })
  res.search = resource({ room_types: { STD: { room_type_name: 'Standard', min_available: 3, bookable: true, fits_occupancy: true } } })
  res.assignable = resource([{ name: 'ROOM-101', room_number: '101', ready: true }])
  res.quote = resource({ lines: [], total_amount: 1000, average_nightly_rate: 1000, currency: 'HTG', departure_time: '17:05:00' })
  res.guests = resource([])
  res.guest = resource({ name: 'G-2', guest_name: 'Rose Test', mobile_no: '+15550001111' })
  res.create = resource({ guest_name: 'Passing guest', room: '101', reservation: 'R', stay: 'S', folio: 'F', nights: 0 })
  res.plans = resource([])
  res.plans.data = [{ name: 'BLOCK', rate_plan_name: 'Two hours', stay_kind: 'Hourly', block_hours: 2 }]
  window.sessionStorage.setItem(
    'hpms:walk-in-draft',
    JSON.stringify({ step: 2, draft: { guest: 'G-1', guest_name: 'Passing guest', departure_date: '2026-08-09' } }),
  )
})

afterEach(() => vi.useRealTimers())

describe('a stay sold by the block of hours', () => {
  it('keeps the chosen room and ends on the business date', async () => {
    const wrapper = await mountOperational(WalkIn)
    await flush()
    await wrapper.findAll('button').find((b) => b.text().includes('Standard')).trigger('click')
    await flush()
    field(wrapper, 'Select a room').vm.$emit('update:modelValue', 'ROOM-101')
    await flush()
    field(wrapper, 'Rate plan').vm.$emit('update:modelValue', 'BLOCK')
    await flush()

    expect(field(wrapper, 'Select a room').vm.$attrs.modelValue).toBe('ROOM-101')
    expect(wrapper.find('input[type=time]').element.value).toBe('15:05')
    expect(res.search.fetch).toHaveBeenCalledTimes(1)
    const hourly = res.quote.fetch.mock.calls.map(([params]) => params).filter((params) => params.rate_plan === 'BLOCK')
    expect(hourly.every((params) => params.arrival_time === '15:05')).toBe(true)
    expect(res.quote.fetch).toHaveBeenLastCalledWith(
      expect.objectContaining({ arrival: BUSINESS_DATE, departure: BUSINESS_DATE, walk_in: 1, arrival_time: '15:05', blocks: 1 }),
    )

    await wrapper.findAll('button').find((b) => b.text() === 'Next').trigger('click')
    await flush()
    await wrapper.findAll('button').find((b) => b.text() === 'Check in walk-in').trigger('click')
    await flush()

    expect(res.create.submit).toHaveBeenCalledWith(
      expect.objectContaining({ room: 'ROOM-101', departure_date: BUSINESS_DATE, arrival_time: '15:05', blocks: 1 }),
    )
  })

  it('goes on with a room to be cleaned only once the override is asked', async () => {
    res.assignable = resource([{ name: 'ROOM-101', room_number: '101', ready: false }])
    const wrapper = await mountOperational(WalkIn)
    await chooseTwoHours(wrapper)
    const next = () => wrapper.findAll('button').find((b) => b.text() === 'Next')
    expect(wrapper.text()).toContain('has not been released by housekeeping')
    expect(next().attributes('disabled')).toBeDefined()

    field(wrapper, en['page.walk_in.override_checkbox']).vm.$emit('update:modelValue', true)
    await flush()
    field(wrapper, en['page.walk_in.override_reason']).vm.$emit('update:modelValue', 'The guest waits')
    await flush()
    expect(wrapper.text()).not.toContain('has not been released by housekeeping')
    expect(next().attributes('disabled')).toBeUndefined()
  })

  it('says when the hours end the next day', async () => {
    res.quote = resource({ lines: [], total_amount: 1000, currency: 'HTG', departure_time: '01:00:00', ends_next_day: 1 })
    const wrapper = await mountOperational(WalkIn)
    await flush()
    await wrapper.findAll('button').find((b) => b.text().includes('Standard')).trigger('click')
    await flush()
    field(wrapper, 'Select a room').vm.$emit('update:modelValue', 'ROOM-101')
    field(wrapper, 'Rate plan').vm.$emit('update:modelValue', 'BLOCK')
    await flush()
    expect(wrapper.text()).toContain('until 01:00 the next day')

    await wrapper.findAll('button').find((b) => b.text() === 'Next').trigger('click')
    await flush()
    expect(wrapper.text()).toContain('until 01:00 the next day')
  })

  it('shows the day the hours fall on when the night audit has not run', async () => {
    // Half past midnight on the 9th in Port-au-Prince, and the hotel is still on the 8th.
    vi.setSystemTime(new Date('2026-08-09T04:30:00Z'))
    res.quote = resource({
      lines: [{ rate_date: '2026-08-09', net_rate: 1000 }],
      total_amount: 1000,
      currency: 'HTG',
      departure_time: '02:30:00',
    })
    const wrapper = await mountOperational(WalkIn)
    await chooseTwoHours(wrapper)
    expect(res.quote.fetch).toHaveBeenLastCalledWith(expect.objectContaining({ walk_in: 1, arrival_time: '00:30' }))
    await press(wrapper, 'Next')

    const line = (label) => wrapper.findAll('dl > div').find((row) => row.find('dt').text() === label).find('dd').text()
    expect(line('Arrival')).toBe(formatDate('2026-08-09'))
    expect(line('Departure')).toBe(`${formatDate('2026-08-09')} until 02:30`)
  })

  it('asks the clock again for the next guest', async () => {
    const wrapper = await mountOperational(WalkIn)
    await chooseTwoHours(wrapper)
    await press(wrapper, 'Next')
    await press(wrapper, 'Check in walk-in')
    vi.setSystemTime(new Date('2026-08-08T21:40:00Z'))
    await press(wrapper, 'Start another walk-in')
    wrapper.findComponent({ name: 'Autocomplete' }).vm.$emit('update:modelValue', { label: 'Next guest', value: 'G-2' })
    await flush()
    await press(wrapper, 'Next')
    await press(wrapper, 'Next')
    await chooseTwoHours(wrapper)

    // 21:40 UTC is 17:40 in Port-au-Prince; the first guest came at 15:05.
    expect(res.quote.fetch).toHaveBeenLastCalledWith(expect.objectContaining({ arrival_time: '17:40', blocks: 1 }))
  })
})

describe('a room type that is full for the night', () => {
  const card = (wrapper) => wrapper.findAll('button').find((button) => button.text().includes('Standard'))
  const next = (wrapper) => wrapper.findAll('button').find((button) => button.text() === 'Next')

  beforeEach(() => {
    res.search = resource({ room_types: { STD: { room_type_name: 'Standard', min_available: 0, bookable: false, fits_occupancy: true } } })
  })

  it('is sold by the hour in a room that is free for the hours', async () => {
    const wrapper = await mountOperational(WalkIn)
    await flush()
    expect(card(wrapper).text()).toContain('A stay by the hour may still fit')
    await card(wrapper).trigger('click')
    await flush()
    // No room for the night is offered, and the desk is told what to choose.
    expect(field(wrapper, 'Select a room')).toBeUndefined()
    expect(wrapper.text()).toContain('Choose a rate plan by the hour or for the day')
    expect(res.assignable.fetch).not.toHaveBeenCalled()

    field(wrapper, 'Rate plan').vm.$emit('update:modelValue', 'BLOCK')
    await flush()
    expect(res.assignable.fetch).toHaveBeenLastCalledWith(
      expect.objectContaining({ arrival: BUSINESS_DATE, departure: BUSINESS_DATE, arrival_time: '15:05', departure_time: '17:05:00', walk_in: 1 }),
    )
    expect(wrapper.text()).not.toContain('Average nightly rate')
    field(wrapper, 'Select a room').vm.$emit('update:modelValue', 'ROOM-101')
    await flush()
    await press(wrapper, 'Next')
    expect(wrapper.text()).not.toContain('Average nightly rate')
    await press(wrapper, 'Check in walk-in')
    expect(res.create.submit).toHaveBeenCalledWith(expect.objectContaining({ room: 'ROOM-101', rate_plan: 'BLOCK' }))
  })

  it('gives the room back when the plan goes back to nights', async () => {
    const wrapper = await mountOperational(WalkIn)
    await chooseTwoHoursThenRoom(wrapper)
    expect(next(wrapper).attributes('disabled')).toBeUndefined()

    field(wrapper, 'Rate plan').vm.$emit('update:modelValue', '')
    await flush()
    expect(field(wrapper, 'Select a room')).toBeUndefined()
    expect(next(wrapper).attributes('disabled')).toBeDefined()

    field(wrapper, 'Rate plan').vm.$emit('update:modelValue', 'BLOCK')
    await flush()
    expect(field(wrapper, 'Select a room').vm.$attrs.modelValue).toBe('')
  })

  it('stays closed where only nights are sold', async () => {
    res.plans.data = [{ name: 'NIGHT', rate_plan_name: 'Night', stay_kind: 'Night' }]
    const wrapper = await mountOperational(WalkIn)
    await flush()

    expect(card(wrapper).attributes('disabled')).toBeDefined()
    expect(card(wrapper).text()).toContain('Not bookable for these dates')
  })
})

/** The type, the plan sold by two hours, then the room. */
async function chooseTwoHoursThenRoom(wrapper) {
  await flush()
  await wrapper.findAll('button').find((b) => b.text().includes('Standard')).trigger('click')
  await flush()
  field(wrapper, 'Rate plan').vm.$emit('update:modelValue', 'BLOCK')
  await flush()
  field(wrapper, 'Select a room').vm.$emit('update:modelValue', 'ROOM-101')
  await flush()
}

/** A request that fails as the page's do: the last answer stays, and the error is kept. */
function failing(it, message) {
  return async () => {
    it.error = { messages: [message] }
    throw it.error
  }
}

describe('the rooms of a guest who stays the night', () => {
  it('are asked for from now, and say why none is left before check-in time', async () => {
    const wrapper = await mountOperational(WalkIn)
    await flush()
    await wrapper.findAll('button').find((b) => b.text().includes('Standard')).trigger('click')
    await flush()
    expect(res.assignable.fetch).toHaveBeenLastCalledWith(
      expect.objectContaining({ arrival: BUSINESS_DATE, departure: '2026-08-09', walk_in: 1 }),
    )

    res.assignable.fetch.mockImplementation(failing(res.assignable, 'kept until 14:00 for short stays already sold'))
    await wrapper.findAll('button').find((b) => b.text().includes('Standard')).trigger('click')
    await flush()
    expect(wrapper.text()).toContain('kept until 14:00')
  })
})

describe('the price and the rooms of a stay by the hour', () => {
  const next = (wrapper) => wrapper.findAll('button').find((button) => button.text() === 'Next')
  const timeTo = async (wrapper, value) => {
    field(wrapper, 'From (time)').vm.$emit('update:modelValue', value)
    await flush()
  }

  it('says why no room is left when the hours are counted out', async () => {
    const wrapper = await mountOperational(WalkIn)
    await chooseTwoHoursThenRoom(wrapper)
    res.assignable.fetch.mockImplementation(failing(res.assignable, 'Only 0 room(s) of type Standard are free'))
    await timeTo(wrapper, '16:00')

    expect(wrapper.text()).toContain('Only 0 room(s) of type Standard are free')
    expect(next(wrapper).attributes('disabled')).toBeDefined()
  })

  it('keeps the room while an hour is typed again', async () => {
    const wrapper = await mountOperational(WalkIn)
    await chooseTwoHoursThenRoom(wrapper)
    const lists = res.assignable.fetch.mock.calls.length
    const answer = res.quote.fetch.getMockImplementation()

    res.quote.fetch.mockImplementation(failing(res.quote, 'An hourly stay needs an arrival time'))
    await timeTo(wrapper, '')
    expect(res.assignable.fetch).toHaveBeenCalledTimes(lists)                    // nothing says which hours to ask for
    expect(wrapper.text()).toContain('The free rooms are listed once the hours have a price')
    expect(next(wrapper).attributes('disabled')).toBeDefined()

    res.quote.fetch.mockImplementation((params) => ((res.quote.error = null), answer(params)))
    await timeTo(wrapper, '18:00')
    expect(field(wrapper, 'Select a room').vm.$attrs.modelValue).toBe('ROOM-101')
    expect(next(wrapper).attributes('disabled')).toBeUndefined()
  })

  it('asks once for changes made together, and in the order they are made', async () => {
    const wrapper = await mountOperational(WalkIn)
    await chooseTwoHoursThenRoom(wrapper)
    expect(res.quote.fetch.mock.calls.filter(([params]) => params.rate_plan === 'BLOCK')).toHaveLength(1)

    const answers = []
    res.assignable.fetch.mockImplementation(() => new Promise((resolve) => answers.push(resolve)))
    await timeTo(wrapper, '16:00')
    await timeTo(wrapper, '19:00')
    expect(answers).toHaveLength(1)                                              // 19:00 waits for the answer to 16:00
    answers[0]()
    await flush()
    expect(answers).toHaveLength(2)
    expect(res.assignable.fetch).toHaveBeenLastCalledWith(expect.objectContaining({ arrival_time: '19:00' }))
  })

  it('waits for the plans before the rooms of a draft', async () => {
    window.sessionStorage.setItem(
      'hpms:walk-in-draft',
      JSON.stringify({
        step: 3,
        draft: {
          guest: 'G-1', guest_name: 'Passing guest', departure_date: '2026-08-09', adults: 1,
          room_type: 'STD', room: 'ROOM-101', rate_plan: 'BLOCK', arrival_time: '15:00', blocks: 1,
        },
      }),
    )
    const plans = res.plans.data
    res.plans.data = null
    const wrapper = await mountOperational(WalkIn)
    await flush()
    expect(res.assignable.fetch).not.toHaveBeenCalled()

    res.plans.data = plans
    await flush()
    expect(res.assignable.fetch).toHaveBeenCalledTimes(1)
    await press(wrapper, 'Check in walk-in')
    expect(res.create.submit).toHaveBeenCalledWith(expect.objectContaining({ room: 'ROOM-101', arrival_time: '15:00' }))
  })
})

describe('a walk-in opened from the page of a guest', () => {
  const draft = () => JSON.parse(window.sessionStorage.getItem('hpms:walk-in-draft'))

  it('starts with that guest and keeps the dates already typed', async () => {
    const wrapper = await mountOperational(WalkIn, { at: '/walk-in?guest=G-2' })
    await flush()

    expect(res.guest.fetch).toHaveBeenCalledWith({ guest: 'G-2' })
    expect(wrapper.text()).toContain('Rose Test')
    expect(wrapper.text()).toContain('+15550001111')
    expect(draft()).toMatchObject({ step: 0, draft: { guest: 'G-2', guest_name: 'Rose Test', departure_date: '2026-08-09' } })
    await press(wrapper, 'Next')
    expect(draft().step).toBe(1)
  })

  it('goes on where the desk was when the draft is for that guest already', async () => {
    res.guest = resource({ name: 'G-1', guest_name: 'Passing guest' })
    await mountOperational(WalkIn, { at: '/walk-in?guest=G-1' })
    await flush()

    expect(draft()).toMatchObject({ step: 2, draft: { guest: 'G-1' } })
  })

  it('asks for no guest without one in the address', async () => {
    await mountOperational(WalkIn)
    await flush()

    expect(res.guest.fetch).not.toHaveBeenCalled()
  })
})
