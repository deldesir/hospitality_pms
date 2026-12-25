<!--
  Booking requests sent from outside, and what the reception does about them.

  Waiting requests come first, the one due soonest on top. Then the confirmed
  guests who have not come by the hour their room was held until. The minutes
  come from the server with the list, which is asked again every half minute,
  so a screen whose clock is wrong still shows the right ones.
-->
<template>
  <div>
    <PageHeader
      :title="t('page.booking_requests.title')"
      :subtitle="property.active.value?.property_name || ''"
    >
      <template #actions>
        <BookingRequestSound />
        <Button variant="subtle" :loading="board.loading" @click="reload">
          <template #prefix><FeatherIcon name="refresh-cw" class="size-4" /></template>
          {{ t('common.refresh') }}
        </Button>
      </template>
    </PageHeader>

    <ErrorState v-if="board.error && !lists" :error="board.error" :on-retry="reload" />

    <LoadingState v-else-if="!lists" />

    <div v-else class="space-y-6 p-5">
      <p v-if="board.error" class="text-p-sm text-ink-red-3">{{ t('page.booking_requests.stale') }}</p>

      <!-- What the last action did. It stays: the person may have looked away. -->
      <div role="status">
        <p
          v-if="outcome"
          class="flex flex-wrap items-center gap-3 rounded border p-3 text-p-sm"
          :class="outcome.failed
            ? 'border-outline-amber-1 bg-surface-amber-1 text-ink-amber-3'
            : 'border-outline-gray-1 bg-surface-gray-1 text-ink-gray-8'"
        >
          {{ outcome.text }}
          <RouterLink
            v-if="outcome.reservation"
            class="underline"
            :to="{ name: 'Reservation', params: { id: outcome.reservation } }"
          >
            {{ t('page.booking_requests.open_reservation') }}
          </RouterLink>
        </p>
      </div>

      <section data-list="waiting">
        <h2 class="mb-2 text-base font-semibold text-ink-gray-9">{{ t('page.booking_requests.waiting') }}</h2>
        <p v-if="!lists.waiting.length" class="text-p-sm text-ink-gray-6">
          {{ t('page.booking_requests.waiting_empty') }}
        </p>
        <ul v-else :class="LIST">
          <BookingRequestRow v-for="row in lists.waiting" :key="row.name" :row="row">
            <Badge :theme="row.minutes_left < 5 ? 'red' : 'orange'" variant="subtle" :label="timeLeftLabel(row)" />
            <p v-if="newPrices[row.name]" class="text-p-sm text-ink-amber-3">
              {{ t('page.booking_requests.price_changed', newPrices[row.name].words) }}
            </p>
            <template #actions>
              <Button variant="solid" :disabled="Boolean(busy)" :loading="busy === row.name" @click="confirm(row)">
                {{ newPrices[row.name]
                  ? t('page.booking_requests.confirm_at', newPrices[row.name].words)
                  : t('common.confirm') }}
              </Button>
              <Button variant="subtle" :disabled="Boolean(busy)" @click="act(row, 'decline')">
                {{ t('page.booking_requests.decline') }}
              </Button>
              <CallOnlyButton :row="row" />
            </template>
          </BookingRequestRow>
        </ul>
      </section>

      <section v-if="lists.late.length" data-list="late">
        <h2 class="mb-2 text-base font-semibold text-ink-gray-9">{{ t('page.booking_requests.late') }}</h2>
        <ul :class="LIST">
          <BookingRequestRow v-for="row in lists.late" :key="row.name" :row="row">
            <Badge
              theme="red"
              variant="subtle"
              :label="t('page.booking_requests.held_until', { time: hotelHour(row.held_until), day: hotelDay(row.held_until) })"
            />
            <template #actions>
              <Button variant="solid" :disabled="Boolean(busy)" :loading="busy === row.name" @click="act(row, 'release')">
                {{ t('page.booking_requests.release') }}
              </Button>
              <Button variant="subtle" @click="router.push({ name: 'Reservation', params: { id: row.reservation } })">
                {{ t('page.booking_requests.open_reservation') }}
              </Button>
              <CallOnlyButton :row="row" />
            </template>
          </BookingRequestRow>
        </ul>
      </section>

      <section v-if="lists.messages.length" data-list="messages">
        <h2 class="mb-2 text-base font-semibold text-ink-gray-9">{{ t('page.booking_requests.messages') }}</h2>
        <ul :class="LIST">
          <BookingRequestRow v-for="row in lists.messages" :key="row.name" :row="row">
            <p class="text-xs text-ink-gray-5">{{ hotelDay(row.received_at) }} {{ hotelHour(row.received_at) }}</p>
            <template #actions>
              <Button variant="subtle" :disabled="Boolean(busy)" @click="act(row, 'closeMessage')">
                {{ t('page.booking_requests.message_done') }}
              </Button>
              <CallOnlyButton :row="row" />
            </template>
          </BookingRequestRow>
        </ul>
      </section>

      <section v-if="lists.call_only.length" data-list="call-only">
        <h2 class="mb-2 text-base font-semibold text-ink-gray-9">{{ t('page.booking_requests.call_only_title') }}</h2>
        <ul :class="LIST">
          <BookingRequestRow v-for="row in lists.call_only" :key="row.name" :row="row">
            <p v-if="row.unclaimed > 1" class="text-p-sm text-ink-gray-6">
              {{ t('page.booking_requests.unclaimed', { count: row.unclaimed }) }}
            </p>
            <template #actions>
              <Button variant="subtle" :disabled="Boolean(busy)" @click="act(row, 'setCallOnly', { call_only: 0 })">
                {{ t('page.booking_requests.serve_again') }}
              </Button>
            </template>
          </BookingRequestRow>
        </ul>
      </section>
    </div>
  </div>
</template>

<script setup>
import { Badge, Button, FeatherIcon } from 'frappe-ui'
import { computed, h, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { RouterLink, useRouter } from 'vue-router'

import BookingRequestRow from '@/components/BookingRequestRow.vue'
import BookingRequestSound from '@/components/BookingRequestSound.vue'
import PageHeader from '@/components/PageHeader.vue'
import ErrorState from '@/components/states/ErrorState.vue'
import LoadingState from '@/components/states/LoadingState.vue'
import {
  bookingRequestActions,
  bookingRequestBoardResource,
  hotelDay,
  hotelHour,
  timeLeftLabel,
} from '@/resources/bookingRequests'
import { bookingRequests } from '@/stores/bookingRequests'
import { property } from '@/stores/property'
import { normaliseError } from '@/utils/errors'
import { formatCurrency } from '@/utils/format'
import { t } from '@/utils/i18n'

const RELOAD_INTERVAL_MS = 30_000

const LIST = 'divide-y divide-outline-gray-1 rounded border border-outline-gray-1'

/** What a done action says. The other two show in the lists themselves. */
const DONE = {
  confirm: 'page.booking_requests.done.confirmed',
  decline: 'page.booking_requests.done.declined',
  release: 'page.booking_requests.done.released',
}

const router = useRouter()
const board = bookingRequestBoardResource()
const actions = bookingRequestActions()

/** The request being answered. One at a time: two answers at once would share a resource. */
const busy = ref('')
const outcome = ref(null)

/** Requests whose price is no longer what the guest was shown, awaiting a second yes. */
const newPrices = reactive({})

let timer = null

/** The lists, unless they are still those of the property left a moment ago. */
const lists = computed(() => (board.data?.property === property.activeName.value ? board.data : null))

async function reload() {
  try {
    await board.fetch({ property: property.activeName.value })
  } catch {
    // Shown from `board.error`: in place of the lists, or above them.
    return
  }
  bookingRequests.listed((lists.value?.waiting || []).map((row) => row.name))
}

async function act(row, action, params = {}) {
  busy.value = row.name
  outcome.value = null

  try {
    const answer = await actions[action].submit({ request: row.name, ...params })

    if (answer?.error === 'price_changed') {
      newPrices[row.name] = {
        total: answer.total,
        words: {
          total: formatCurrency(answer.total, answer.currency),
          shown: formatCurrency(answer.shown_total, answer.currency),
        },
      }
    } else if (answer?.error) {
      outcome.value = { failed: true, text: refusal(answer) }
    } else if (DONE[action]) {
      outcome.value = { text: t(DONE[action]), reservation: answer?.reservation }
    }
  } catch (error) {
    outcome.value = { failed: true, text: normaliseError(error).message }
  } finally {
    busy.value = ''
  }

  // Whatever the answer was, the lists have moved on, and so has the count.
  await Promise.all([reload(), bookingRequests.refresh()])
}

function confirm(row) {
  const accepted = newPrices[row.name]

  return act(row, 'confirm', accepted ? { accepted_total: accepted.total } : {})
}

function refusal(answer) {
  const cancelled = answer.error === 'already_answered' && answer.state === 'cancelled'

  return t(`page.booking_requests.error.${cancelled ? 'cancelled' : answer.error}`)
}

/** Beside a request, a late guest and a message alike, so written once. */
function CallOnlyButton({ row }) {
  if (lists.value.call_only.some(({ number }) => number === row.number)) return null

  return h(
    Button,
    {
      variant: 'ghost',
      disabled: Boolean(busy.value),
      title: t('page.booking_requests.call_only_hint'),
      onClick: () => act(row, 'setCallOnly', { call_only: 1 }),
    },
    () => t('page.booking_requests.call_only'),
  )
}
CallOnlyButton.props = ['row']

onMounted(() => {
  timer = window.setInterval(reload, RELOAD_INTERVAL_MS)
})

onBeforeUnmount(() => window.clearInterval(timer))

watch(
  () => property.activeName.value,
  () => {
    outcome.value = null
    reload()
  },
  { immediate: true },
)
</script>
