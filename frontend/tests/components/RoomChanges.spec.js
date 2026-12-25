/**
 * The help beside an empty room list: which booking has to change room to free one.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flush, mountOperational, resetStores, stubProperty, stubSession } from '../helpers'

const { res } = vi.hoisted(() => ({ res: {} }))

vi.mock('@/resources/availability', () => ({
  assignableRoomsResource: () => res.rooms,
  roomChangesResource: () => res.changes,
}))
vi.mock('@/resources/reservations', async (importOriginal) => ({
  ...(await importOriginal()),
  assignRoomResource: () => ({ submit: vi.fn() }),
}))

const { reactive } = await import('vue')
const { default: RoomChanges } = await import('@/components/RoomChanges.vue')
const { default: AssignRoomDialog } = await import('@/components/AssignRoomDialog.vue')

const CHANGE = {
  reservation: 'RES-7',
  room_line: 'LINE-7',
  guest_name: 'Rose Pierre',
  arrival_date: '2026-08-09',
  departure_date: '2026-08-10',
  from_number: '101',
  to_number: '102',
}
const LINE = { name: 'LINE-1', room_type: 'STD', arrival_date: '2026-08-08', departure_date: '2026-08-10' }

function resource(answer) {
  const it = reactive({ data: null, loading: false, error: null })
  it.fetch = vi.fn(async () => (it.data = answer))
  it.reset = vi.fn(() => (it.data = null))
  return it
}

beforeEach(() => {
  resetStores()
  stubProperty({})
  stubSession(['Front Desk Agent'])
  res.rooms = resource([])
  res.changes = resource({ fits: true, changes: [CHANGE] })
})

describe('the changes that free a room', () => {
  it('names the guest, both rooms and the reservation to open', async () => {
    const wrapper = await mountOperational(RoomChanges, { props: { changes: [CHANGE] } })
    expect(wrapper.text()).toContain('Rose Pierre')
    expect(wrapper.text()).toContain('from room 101 to room 102')
    expect(wrapper.text()).toContain('once this booking changes room')
    expect(wrapper.find('a').attributes('href')).toContain('/reservations/RES-7')
    expect(res.changes.fetch).not.toHaveBeenCalled()
  })

  it('shows the reservation when the guest may not be named', async () => {
    const wrapper = await mountOperational(RoomChanges, { props: { changes: [{ ...CHANGE, guest_name: null }] } })
    expect(wrapper.text()).toContain('RES-7')
  })

  it('says when no change of rooms helps', async () => {
    res.changes = resource({ fits: false, changes: [] })
    const wrapper = await mountOperational(RoomChanges, { props: { ask: { room_type: 'STD' } } })
    await flush()
    expect(wrapper.text()).toContain('No change of rooms frees one')
  })

  it('says when a guest who came early has to wait for check-in time', async () => {
    res.changes = resource({ fits: true, changes: [], free_from: '14:00' })
    const wrapper = await mountOperational(RoomChanges, { props: { ask: { room_type: 'STD', at_the_desk: 1 } } })
    await flush()
    expect(wrapper.text()).toContain('from check-in time, 14:00')
    expect(wrapper.text()).not.toContain('No change of rooms')
  })

  it('shows nothing when the server cannot tell', async () => {
    res.changes = resource({ fits: null, changes: [] })
    const wrapper = await mountOperational(RoomChanges, { props: { ask: { room_type: 'STD' } } })
    await flush()
    expect(wrapper.text()).toBe('')
  })
})

describe('assigning a room', () => {
  async function opened() {
    const wrapper = await mountOperational(AssignRoomDialog, { props: { modelValue: false, reservation: 'RES-1', line: LINE } })
    await wrapper.setProps({ modelValue: true })
    await flush()
    return wrapper
  }

  it('asks which room has to change when the list is empty', async () => {
    const wrapper = await opened()
    expect(res.changes.fetch).toHaveBeenCalledWith(
      expect.objectContaining({ room_type: 'STD', arrival: '2026-08-08', departure: '2026-08-10', exclude_line: 'LINE-1' }),
    )
    expect(wrapper.findComponent(RoomChanges).text()).toContain('Rose Pierre')
  })

  it('does not ask while a room is free', async () => {
    res.rooms = resource([{ name: 'ROOM-101', room_number: '101', ready: true }])
    await opened()
    expect(res.changes.fetch).not.toHaveBeenCalled()
  })
})
