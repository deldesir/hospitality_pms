/**
 * The check-in screen when the server keeps the last room for another stay.
 *
 * The desk reads why, and somebody who may sell beyond the count can give the room all the
 * same, with a reason. Nobody else sees that choice, nor does a property that never overbooks.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flush, mountOperational, resetStores, stubProperty, stubSession } from '../helpers'

const { res } = vi.hoisted(() => ({ res: {} }))

vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal()),
  useRoute: () => ({ params: { reservation: 'RES-1' } }),
}))
vi.mock('@/resources/availability', () => ({ assignableRoomsResource: () => res.rooms }))
vi.mock('@/resources/reservations', () => ({ reservationResource: () => res.reservation }))
vi.mock('@/resources/guests', async (importOriginal) => ({ ...(await importOriginal()), getGuestResource: () => res.guest }))
vi.mock('@/resources/stays', async (importOriginal) => ({ ...(await importOriginal()), checkInResource: () => res.checkIn }))

const { reactive } = await import('vue')
const { default: CheckIn } = await import('@/pages/CheckIn.vue')

const KEPT = 'The rooms of type STD still free are kept until 14:00 for short stays already sold.'
const GIVE = 'Give the room all the same'

function resource(answer) {
  const it = reactive({ data: null, loading: false, error: null })
  it.fetch = vi.fn(async () => (it.data = answer))
  it.submit = vi.fn()
  return it
}

const field = (wrapper, label) =>
  wrapper.findAllComponents({ name: 'FormControl' }).find((control) => control.props('label') === label)

async function press(wrapper) {
  await wrapper.findAll('button').find((b) => b.text() === 'Check in').trigger('click')
  await flush()
}

/** The room chosen, and the check-in refused with this type of error. */
async function refusedWith(excType) {
  res.checkIn.submit.mockRejectedValueOnce({ exc_type: excType, messages: [KEPT] })
  const wrapper = await mountOperational(CheckIn)
  await flush()
  field(wrapper, 'Room').vm.$emit('update:modelValue', 'ROOM-101')
  await flush()
  await press(wrapper)
  return wrapper
}

beforeEach(() => {
  resetStores()
  stubProperty({ overbooking_limit: 1 })
  stubSession(['Front Office Manager'])
  res.reservation = resource({
    reservation: { name: 'RES-1', guest_name: 'Early Guest', reservation_status: 'Confirmed', arrival_date: '2026-08-08' },
    rooms: [{ name: 'LINE-1', room_type: 'STD', arrival_date: '2026-08-08', departure_date: '2026-08-09', adults: 1, children: 0 }],
  })
  res.rooms = resource([{ name: 'ROOM-101', room_number: '101', ready: true }])
  res.guest = resource(null)
  res.checkIn = resource(null)
})

describe('a room kept for a short stay', () => {
  it('is given with a reason by somebody who may', async () => {
    const wrapper = await refusedWith('AvailabilityError')
    expect(wrapper.text()).toContain('kept until 14:00')
    expect(res.checkIn.submit.mock.calls[0][0].allow_overbooking).toBeUndefined()

    field(wrapper, GIVE).vm.$emit('update:modelValue', true)
    await flush()
    await press(wrapper)
    expect(res.checkIn.submit).toHaveBeenCalledTimes(1) // no reason yet, so the button is off

    field(wrapper, 'Reason for giving it').vm.$emit('update:modelValue', ' A guest of the owner ')
    await flush()
    res.checkIn.submit.mockResolvedValueOnce({ stay: 'S', folio: 'F', room: 'ROOM-101' })
    await press(wrapper)
    expect(res.checkIn.submit.mock.calls[1][0]).toMatchObject({
      room: 'ROOM-101',
      allow_overbooking: 1,
      overbooking_reason: 'A guest of the owner',
    })
  })

  it('stays kept for a desk agent, for a property that never overbooks and after another refusal', async () => {
    stubSession(['Front Office Agent'])
    expect(field(await refusedWith('AvailabilityError'), GIVE)).toBeUndefined()

    stubSession(['Front Office Manager'])
    stubProperty({ overbooking_limit: 0 })
    expect(field(await refusedWith('AvailabilityError'), GIVE)).toBeUndefined()

    stubProperty({ overbooking_limit: 1 })
    expect(field(await refusedWith('HospitalityPMSError'), GIVE)).toBeUndefined()
  })
})
