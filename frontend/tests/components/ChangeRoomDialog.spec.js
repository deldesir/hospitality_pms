/**
 * A guest who moves: a room that has to be cleaned first is shown, and the move waits for it.
 */
import { DOMWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flush, mountOperational, resetStores, stubProperty, stubSession } from '../helpers'

const { res } = vi.hoisted(() => ({ res: {} }))

vi.mock('@/resources/availability', () => ({ assignableRoomsResource: () => res.rooms }))
vi.mock('@/resources/stays', async (importOriginal) => ({
  ...(await importOriginal()),
  changeRoomResource: () => res.change,
}))

const { reactive } = await import('vue')
const { default: ChangeRoomDialog } = await import('@/components/ChangeRoomDialog.vue')

const STAY = { name: 'STAY-1', room: '101', room_type: 'STD', arrival_date: '2026-08-08', departure_date: '2026-08-10' }
const page = new DOMWrapper(document.body)
const button = () => page.findAll('button').find((one) => one.text() === 'Move room')

let wrapper
const control = (label) => wrapper.findAllComponents({ name: 'FormControl' }).find((one) => one.props('label') === label)

beforeEach(async () => {
  document.body.innerHTML = ''
  resetStores()
  stubProperty({})
  stubSession(['Front Desk Agent'])
  res.change = { submit: vi.fn(async () => ({})) }
  res.rooms = reactive({ data: null, loading: false, error: null })
  res.rooms.fetch = vi.fn(async () => {
    res.rooms.data = [
      { name: 'R2', room_number: '102', ready: true },
      { name: 'R3', room_number: '103', ready: false },
    ]
  })
  wrapper = await mountOperational(ChangeRoomDialog, { props: { modelValue: false, stay: STAY } })
  await wrapper.setProps({ modelValue: true })
  await flush()
  control('Why is the guest moving?').vm.$emit('update:modelValue', 'Noise')
})

describe('the room a guest moves to', () => {
  it('is taken when it is ready', async () => {
    control('New room').vm.$emit('update:modelValue', 'R2')
    await flush()
    expect(page.text()).not.toContain('has to be cleaned')
    await button().trigger('click')
    expect(res.change.submit).toHaveBeenCalledWith({ stay: 'STAY-1', new_room: 'R2', reason: 'Noise' })
  })

  it('waits when it has to be cleaned', async () => {
    control('New room').vm.$emit('update:modelValue', 'R3')
    await flush()
    expect(page.text()).toContain('This room has to be cleaned before the guest moves.')
    expect(button().attributes('disabled')).toBeDefined()
  })
})
