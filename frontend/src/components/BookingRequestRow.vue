<!--
  One booking request on the reception's page: who, which room and when on one
  side, what to do about it on the other.
-->
<template>
  <li class="flex flex-wrap items-center gap-x-6 gap-y-3 p-4">
    <div class="min-w-0 flex-1 space-y-0.5">
      <p class="font-medium text-ink-gray-9">
        {{ row.guest_name || t('page.booking_requests.no_name') }}
        <a
          v-if="row.number"
          :href="`tel:${row.number}`"
          dir="ltr"
          class="ms-2 text-p-sm font-normal text-ink-gray-6 underline"
        >{{ row.number }}</a>
      </p>
      <p v-if="row.day" class="text-p-sm text-ink-gray-8">
        {{ row.room_label }} · {{ stayLabel(row) }} · {{ formatCurrency(row.total, row.currency) }}
      </p>
      <p v-if="row.message" class="whitespace-pre-line text-p-sm text-ink-gray-8">{{ row.message }}</p>
      <p v-if="row.code" class="text-xs text-ink-gray-5">
        {{ t('page.booking_requests.code', { code: row.code }) }}
      </p>
      <slot />
    </div>
    <div class="flex flex-wrap items-center gap-2">
      <slot name="actions" />
    </div>
  </li>
</template>

<script setup>
import { stayLabel } from '@/resources/bookingRequests'
import { formatCurrency } from '@/utils/format'
import { t } from '@/utils/i18n'

defineProps({
  row: { type: Object, required: true },
})
</script>
