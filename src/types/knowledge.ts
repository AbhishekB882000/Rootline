import type { BaseRecord } from './common'

export type KnowledgeType =
  | 'rca'
  | 'known_issue'
  | 'troubleshooting'
  | 'firmware_behavior'
  | 'procedure'
  | 'tool_guide'
  | 'lesson'

export interface KnowledgeEntry extends BaseRecord {
  key: string
  type: KnowledgeType
  title: string
  summary: string
  /** Markdown body. */
  body: string
  products: string[]
  firmwareVersions: string[]
  tags: string[]
  author: string
}
