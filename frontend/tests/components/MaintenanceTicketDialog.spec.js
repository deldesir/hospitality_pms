/**
 * The last day a room out of service is closed, which decides when it is sold again.
 */
import { DOMWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flush, mountOperational, resetStores, stubProperty, stubSession } from '../helpers'

const { res } = vi.hoisted(() => ({ res: {} }))

vi.mock('@/resources/maintenance', async (importOriginal) => ({
  ...(await importOriginal()),
  maintenanceTicketResource: () => res.ticket,
  moveEndResource: () => res.moveEnd,
}))

const { reactive } = await import('vue')
const { default: MaintenanceTicketDialog } = await import('@/components/MaintenanceTicketDialog.vue')

const TICKET = { name: 'MT-1', title: 'Leak', room: '101', ticket_status: 'In Progress', priority: 'High' }

async function opened(closedUntil) {
  res.ticket = reactive({ data: null, loading: false, error: null })
  res.ticket.fetch = vi.fn(async () => {
    res.ticket.data = { ticket: TICKET, work_logs: [], closed_until: closedUntil }
  })
  const wrapper = await mountOperational(MaintenanceTicketDialog, {
    props: { modelValue: false, ticket: TICKET },
  })
  await wrapper.setProps({ modelValue: true })
  await flush()
  return wrapper
}

// The dialog is drawn at the end of the page.
const page = new DOMWrapper(document.body)
const day = () => page.find('input[type="date"]')
const move = () => page.findAll('button').find((button) => button.text() === 'Move the date')

beforeEach(() => {
  document.body.innerHTML = ''
  resetStores()
  stubProperty({})
  stubSession(['Maintenance Manager'])
  res.moveEnd = { submit: vi.fn(async () => ({})) }
})

describe('the last day a room is closed', () => {
  it('is shown and can be moved', async () => {
    const wrapper = await opened('2026-08-09')
    expect(day().element.value).toBe('2026-08-09')
    expect(page.text()).toContain('sold again from the day after')
    expect(move().attributes('disabled')).toBeDefined()

    await day().setValue('2026-08-12')
    await move().trigger('click')
    await flush()
    expect(res.moveEnd.submit).toHaveBeenCalledWith({ ticket: 'MT-1', until_date: '2026-08-12' })
    expect(res.ticket.fetch).toHaveBeenCalledTimes(2)
    expect(wrapper.emitted('changed')).toHaveLength(1)
  })

  it('shows why the server keeps the date', async () => {
    await opened('2026-08-09')
    res.moveEnd.submit = vi.fn(async () => {
      throw new Error('The last day cannot be before today.')
    })
    await day().setValue('2026-08-01')
    await move().trigger('click')
    await flush()
    expect(page.text()).toContain('The last day cannot be before today.')
  })

  it('is not asked for a room that is in service', async () => {
    await opened(null)
    expect(page.text()).toContain('Leak')
    expect(day().exists()).toBe(false)
    expect(move()).toBeUndefined()
  })
})
