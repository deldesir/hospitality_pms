import { useRoute } from 'vue-router'

import { getGuestResource } from '@/resources/guests'

/**
 * Open a page with the guest its address names (`?guest=ID`), as the guest's own page writes it.
 *
 * `choose` receives the record once, when the page opens. A guest this user cannot read leaves
 * the page as it opens without one, with its search ready.
 */
export function useGuestInAddress(choose) {
  const id = String(useRoute().query.guest || '')
  if (!id) return

  const lookup = getGuestResource()
  lookup
    .fetch({ guest: id })
    .then(() => lookup.data?.name && choose(lookup.data))
    .catch(() => {})
}
