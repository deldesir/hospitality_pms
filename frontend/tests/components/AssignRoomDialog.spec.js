/**
 * What the list says of a room that a guest could not enter now, and when the override is asked.
 */
import { DOMWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flush, mountOperational, resetStores, stubProperty, stubSession } from '../helpers'

const { res } = vi.hoisted(() => ({ res: {} }))

vi.mock('@/resources/availability', () => ({
  assignableRoomsResource: () => res.rooms,
  roomChangesResource: () => ({ data: null, fetch: vi.fn(), reset: vi.fn() }),
}))
vi.mock('@/resources/reservations', async (importOriginal) => ({
  ...(await importOriginal()),
  assignRoomResource: () => ({ submit: vi.fn() }),
}))

const { reactive } = await import('vue')
const { default: AssignRoomDialog } = await import('@/components/AssignRoomDialog.vue')

const LINE = { name: 'LINE-1', room_type: 'STD', arrival_date: '2026-08-08', departure_date: '2026-08-10' }
const ROOMS = [
  { name: 'R1', room_number: '101', ready: true, under_repair: false, housekeeping_status: 'Clean' },
  { name: 'R2', room_number: '102', ready: false, under_repair: false, housekeeping_status: 'Dirty' },
  { name: 'R3', room_number: '103', ready: false, under_repair: true, housekeeping_status: 'Clean' },
  { name: 'R4', room_number: '104', ready: false, under_repair: true, housekeeping_status: 'Dirty' },
]
const page = new DOMWrapper(document.body)

let wrapper
const list = () => wrapper.findAllComponents({ name: 'FormControl' }).find((one) => one.props('type') === 'select')

beforeEach(async () => {
  document.body.innerHTML = ''
  resetStores()
  stubProperty({})
  stubSession(['Front Desk Agent'])
  res.rooms = reactive({ data: null, loading: false, error: null })
  res.rooms.fetch = vi.fn(async () => (res.rooms.data = ROOMS))
  res.rooms.reset = vi.fn()
  wrapper = await mountOperational(AssignRoomDialog, { props: { modelValue: false, reservation: 'RES-1', line: LINE } })
  await wrapper.setProps({ modelValue: true })
  await flush()
})

describe('the rooms to assign', () => {
  it('names the ones to be cleaned and the ones under repair', () => {
    const labels = list().vm.$attrs.options.map((option) => option.label)
    expect(labels).toEqual(['101', '102 (Not ready)', '103 (Under repair)', '104 (Under repair)'])
  })

  it('asks for the override only where a room has to be cleaned', async () => {
    const asked = []
    for (const room of ROOMS) {
      list().vm.$emit('update:modelValue', room.name)
      await flush()
      asked.push(page.find('input[type="checkbox"]').exists())
    }
    expect(asked).toEqual([false, true, false, true])
  })
})
