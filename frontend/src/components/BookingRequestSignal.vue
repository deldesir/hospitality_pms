<!--
  A booking request has arrived: said on every page, above it.

  A strip that stays and not a toast that fades: the person at the desk may be
  with a guest when it comes. It goes when the request is answered or expires,
  when somebody closes it, or when the page that lists the requests is opened.
  The outer element is always there, so that a screen reader hears it fill.
-->
<template>
  <div role="status">
    <div
      v-if="request"
      class="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-outline-amber-1 bg-surface-amber-1 px-5 py-2.5"
      data-booking-request-signal
    >
      <FeatherIcon name="message-circle" class="size-4 shrink-0 text-ink-amber-3" />
      <p class="min-w-0 flex-1 text-p-sm text-ink-gray-8">
        <span class="font-semibold">{{ t('page.booking_requests.signal') }}</span>
        · {{ request.room_label }} · {{ stayLabel(request) }}
        · <span class="font-semibold text-ink-amber-3">{{ timeLeftLabel(request) }}</span>
      </p>
      <Button variant="solid" @click="router.push({ name: 'BookingRequests' })">
        {{ t('page.booking_requests.open') }}
      </Button>
      <BookingRequestSound />
      <Button variant="ghost" icon="x" :label="t('common.close')" @click="bookingRequests.markSeen(request.name)" />
    </div>
  </div>
</template>

<script setup>
import { Button, FeatherIcon } from 'frappe-ui'
import { computed, onBeforeUnmount, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import BookingRequestSound from '@/components/BookingRequestSound.vue'
import { stayLabel, timeLeftLabel } from '@/resources/bookingRequests'
import { FRONT_DESK_ROLES } from '@/router/navigation'
import { bookingRequests } from '@/stores/bookingRequests'
import { property } from '@/stores/property'
import { session } from '@/stores/session'
import { t } from '@/utils/i18n'

const route = useRoute()
const router = useRouter()

const request = computed(() => (route.name === 'BookingRequests' ? null : bookingRequests.unseen.value))

// Asked only for those who may answer, at a property that has to do with
// requests, and anew for each property.
watch(
  () =>
    session.hasRole(FRONT_DESK_ROLES) &&
    property.active.value?.shows_booking_requests &&
    property.activeName.value,
  (name) => (name ? bookingRequests.start() : bookingRequests.stop()),
  { immediate: true },
)

onBeforeUnmount(bookingRequests.stop)
</script>
