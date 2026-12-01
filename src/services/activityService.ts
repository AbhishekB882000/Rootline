import type { ActivityEvent, EntityRef } from '@/types'
import { db, respond } from './db'
import { describe, type LinkedRecord } from './linksService'

export interface ActivityItem extends ActivityEvent {
  /** Display info for the entity, resolved at read time. */
  subject?: LinkedRecord
}

const sameRef = (a: EntityRef, b: EntityRef) => a.type === b.type && a.id === b.id

export function recentActivity(limit: number): ActivityItem[] {
  return [...db.activity]
    .sort((a, b) => b.at.localeCompare(a.at))
    .slice(0, limit)
    .map((e) => ({ ...e, subject: describe(e.entity) }))
}

export const activityService = {
  recent(limit = 20): Promise<ActivityItem[]> {
    return respond(recentActivity(limit))
  },

  /** Timeline for one record, including events where it is the related record. Oldest first. */
  forEntity(ref: EntityRef): Promise<ActivityItem[]> {
    return respond(
      db.activity
        .filter((e) => sameRef(e.entity, ref) || (e.related && sameRef(e.related, ref)))
        .sort((a, b) => a.at.localeCompare(b.at))
        .map((e) => ({ ...e, subject: describe(e.entity) })),
    )
  },
}
