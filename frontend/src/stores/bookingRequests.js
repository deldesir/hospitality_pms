/**
 * Booking requests that wait for the reception, for the menu and the signal.
 *
 * Not part of `workload`, on purpose. Those counts are as fresh as the last
 * dashboard load, which is enough for a prompt to go and look; here a guest is
 * waiting and the request expires in minutes, so this one is asked again every
 * half minute from whatever page is open.
 */
import { computed, reactive } from 'vue'

import { pendingBookingRequestsResource } from '@/resources/bookingRequests'
import { property } from '@/stores/property'

const POLL_INTERVAL_MS = 30_000

const nothing = () => ({ count: 0, newest: null })

const state = reactive({
  ...nothing(),
  /** Requests whose signal somebody has closed, or that were read on their page. */
  seen: [],
})

const pending = pendingBookingRequestsResource()

let timer = null

export const bookingRequests = {
  state,

  /** Nothing to show is `null`, not `0`, as for every badge of the menu. */
  badge: computed(() => (state.count > 0 ? state.count : null)),

  /** The last request received, until somebody has seen it. */
  unseen: computed(() => (state.newest && !state.seen.includes(state.newest.name) ? state.newest : null)),

  markSeen(...names) {
    state.seen = [...new Set([...state.seen, ...names])]
  },

  async refresh() {
    const asked = property.activeName.value
    if (!asked) return

    let answer = null
    try {
      answer = await pending.fetch({ property: asked })
    } catch {
      // The next turn asks again. A count that could not be read is no reason
      // to put an error on a page that has nothing to do with requests.
      return
    }

    // The property may have been changed while the answer was on its way.
    if (answer?.property === property.activeName.value) {
      Object.assign(state, { count: answer.count, newest: answer.newest })
    }
  },

  /** Ask now and every half minute. Called by the shell, for users who may answer. */
  start() {
    bookingRequests.stop()
    timer = window.setInterval(bookingRequests.refresh, POLL_INTERVAL_MS)

    return bookingRequests.refresh()
  },

  stop() {
    if (timer) window.clearInterval(timer)
    timer = null
    Object.assign(state, nothing())
  },
}
