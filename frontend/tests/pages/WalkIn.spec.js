/**
 * The walk-in wizard with a rate plan sold by the block of hours.
 *
 * Choosing such a plan keeps the room already chosen, takes the arrival time from the
 * property's clock, and sends a departure on the business date. The day of the hours is the
 * server's answer, and the next guest's hours are not the last one's.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { formatDate } from '@/utils/format'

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
  res.assignable = resource([{ name: 'ROOM-101', room_number: '101', is_ready: true }])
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
