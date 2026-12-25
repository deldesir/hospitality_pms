/**
 * Taking a reservation for someone who is not on file yet.
 *
 * What is defended: a reservation past Draft holds a guest record, so the page registers the
 * guest first and books for that record; a possible duplicate stops there until the desk picks
 * the record on file or creates another; and a booking the server refuses afterwards does not
 * register the same guest twice.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flush, mountOperational, resetStores, stubProperty, stubSession } from '../helpers'

const h = vi.hoisted(() => {
  const resource = (data = null) => ({ data, loading: false, error: null, fetch: vi.fn(), submit: vi.fn(), reset: vi.fn(), reload: vi.fn() })

  return {
    availability: resource({ room_types: { AC: { room_type_name: 'Air-conditioned', min_available: 3, bookable: true } } }),
    quote: resource({ lines: [], currency: 'QAR', total_amount: 40, average_nightly_rate: 40, total_per_room: 40 }),
    guests: resource([]),
    guest: resource(),
    createGuest: resource(),
    createReservation: resource(),
    ratePlans: resource([]),
  }
})

vi.mock('@/resources', async (importOriginal) => ({ ...(await importOriginal()), listResource: () => h.ratePlans }))
vi.mock('@/resources/availability', () => ({ availabilitySearchResource: () => h.availability }))
vi.mock('@/resources/guests', () => ({
  createGuestResource: () => h.createGuest,
  getGuestResource: () => h.guest,
  searchGuestsResource: () => h.guests,
}))
vi.mock('@/resources/reservations', () => ({
  createReservationResource: () => h.createReservation,
  quoteResource: () => h.quote,
}))

const { default: ReservationNew } = await import('@/pages/ReservationNew.vue')
const { default: GuestDuplicateDialog } = await import('@/components/GuestDuplicateDialog.vue')

const ON_FILE = { name: 'GUEST-7', guest_name: 'Rose Test', match_score: 40, match_reasons: ['Same mobile'] }

const button = (wrapper, text) => wrapper.findAll('button').find((candidate) => candidate.text().includes(text))
const booked = () => h.createReservation.submit.mock.calls.map(([{ reservation }]) => reservation)

/** The page filled in for a new guest, up to the last button. */
async function filled() {
  const wrapper = await mountOperational(ReservationNew)
  wrapper.vm.$.setupState.guestMode = 'new'
  await flush(wrapper)
  const labelled = (text) => wrapper.findAll('label').find((label) => label.text() === text).element.control
  for (const [label, value] of [['First name', 'Rose'], ['Last name', 'Test'], ['Mobile', '+15550001111']]) {
    const input = labelled(label)
    input.value = value
    input.dispatchEvent(new Event('input'))
  }
  await button(wrapper, 'Air-conditioned').trigger('click')
  await flush(wrapper)

  return wrapper
}

async function press(wrapper, text) {
  await button(wrapper, text).trigger('click')
  await flush(wrapper)
}

beforeEach(() => {
  resetStores()
  stubProperty()
  stubSession(['Front Office Agent'])
  h.createGuest.submit.mockReset().mockResolvedValue({ created: true, guest: { name: 'GUEST-9', guest_name: 'Rose Test' } })
  h.createReservation.submit.mockReset().mockResolvedValue({ reservation: { name: 'RES-1' } })
})

describe('a reservation for a new guest', () => {
  it('registers the guest and books for that record', async () => {
    await press(await filled(), 'Save as tentative')

    expect(h.createGuest.submit).toHaveBeenCalledWith({
      guest: { first_name: 'Rose', last_name: 'Test', email_id: '', mobile_no: '+15550001111', guest_type: 'Individual' },
      ignore_duplicates: 0,
    })
    expect(booked()).toEqual([expect.objectContaining({ guest: 'GUEST-9', reservation_status: 'Tentative', guest_mobile: '+15550001111' })])
  })

  it('waits for the desk when the guest may be on file, then books for the record picked', async () => {
    h.createGuest.submit.mockResolvedValue({ created: false, duplicates: [ON_FILE] })
    const wrapper = await filled()
    await press(wrapper, 'Save as tentative')
    expect(booked()).toEqual([])

    wrapper.findComponent(GuestDuplicateDialog).vm.$emit('open-guest', 'GUEST-7')
    await flush(wrapper)
    expect(h.createGuest.submit).toHaveBeenCalledTimes(1)
    expect(booked()).toEqual([expect.objectContaining({ guest: 'GUEST-7', reservation_status: 'Tentative' })])
  })

  it('creates another record when the desk says so', async () => {
    h.createGuest.submit.mockResolvedValueOnce({ created: false, duplicates: [ON_FILE] })
    const wrapper = await filled()
    await press(wrapper, 'Save as tentative')

    wrapper.findComponent(GuestDuplicateDialog).vm.$emit('create-anyway')
    await flush(wrapper)
    expect(h.createGuest.submit.mock.calls.map(([call]) => call.ignore_duplicates)).toEqual([0, 1])
    expect(booked()).toEqual([expect.objectContaining({ guest: 'GUEST-9' })])
  })

  it('does not register the guest twice when the booking is refused and tried again', async () => {
    h.createReservation.submit.mockRejectedValueOnce(new Error('No room left'))
    const wrapper = await filled()
    await press(wrapper, 'Save as tentative')
    await press(wrapper, 'Save as tentative')

    expect(h.createGuest.submit).toHaveBeenCalledTimes(1)
    expect(booked().map((row) => row.guest)).toEqual(['GUEST-9', 'GUEST-9'])
  })
})

describe('a reservation opened from the page of a guest', () => {
  const open = async () => {
    const wrapper = await mountOperational(ReservationNew, { at: '/reservations/new?guest=GUEST-7' })
    await flush(wrapper)
    return wrapper
  }

  it('books for that guest without a search', async () => {
    h.guest.fetch.mockImplementation(async () => (h.guest.data = { name: 'GUEST-7', guest_name: 'Rose Test' }))
    const wrapper = await open()
    await button(wrapper, 'Air-conditioned').trigger('click')
    await flush(wrapper)
    await press(wrapper, 'Save as tentative')

    expect(h.guest.fetch).toHaveBeenCalledWith({ guest: 'GUEST-7' })
    expect(booked()).toEqual([expect.objectContaining({ guest: 'GUEST-7' })])
    expect(h.createGuest.submit).not.toHaveBeenCalled()
  })

  it('opens on its search when that guest cannot be read', async () => {
    h.guest.data = null
    h.guest.fetch.mockRejectedValue(new Error('Not permitted'))
    const wrapper = await open()

    expect(wrapper.vm.$.setupState.guestMode).toBe('existing')
    expect(wrapper.vm.$.setupState.guestOption).toBeNull()
  })
})
