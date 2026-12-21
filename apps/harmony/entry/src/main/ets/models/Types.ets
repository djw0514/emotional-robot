export interface UserInfo {
  chat_tools_version?: number;
  web_search_enabled?: boolean;
  private_turn_enabled?: boolean;
  id: string;
  name: string;
  memory_enabled: boolean;
  provider: string;
}

export interface ConversationInfo {
  id: string;
  title: string;
  character_id: string;
  mode?: string;
  scene?: string;
  scene_revision?: number;
}

export interface WebSource {
  title: string;
  url: string;
}

export interface ChatMessage {
  id: string;
  role: string;
  content: string;
  reply_completed?: boolean;
  sources?: WebSource[];
  private_turn?: boolean;
}

export interface MemoryItem {
  id: string;
  content: string;
  kind: string;
  status: string;
  revision: number;
  pinned: boolean;
  source_type: string;
}

export interface MemoryList {
  items: MemoryItem[];
}

export interface MemoryVersion {
  revision: number;
  content: string;
  reason: string;
}

export interface MemoryEvidence {
  id: string;
  content: string;
  conversation_id: string;
}

export interface MemoryDetail extends MemoryItem {
  versions: MemoryVersion[];
  evidence: MemoryEvidence[];
}

export interface StreamPayload {
  request_id: string;
  sequence: number;
  text?: string;
  message?: string;
  memory_ids?: string[];
  status?: string;
  sources?: WebSource[];
}

export interface DeletionJob {
  id: string;
  status: string;
  scope?: string;
  affected_message_count?: number;
  affected_memory_count?: number;
  affected_conversation_count?: number;
}

export interface CharacterInfo {
  id: string;
  name: string;
  description: string;
  personality: string;
  scenario: string;
  first_mes: string;
  mes_example: string;
  mode: string;
  revision: number;
  is_default: boolean;
  archived: boolean;
  worldbook_ids: string[];
}

export interface WorldbookEntry {
  id: string;
  book_id: string;
  title: string;
  keywords: string[];
  content: string;
  enabled: boolean;
  constant: boolean;
  priority: number;
  revision: number;
}

export interface WorldbookInfo {
  id: string;
  name: string;
  scan_depth: number;
  token_budget: number;
  revision: number;
  enabled: boolean;
  entries?: WorldbookEntry[];
}

export interface PersonaInfo {
  name: string;
  description: string;
  revision: number;
}

export interface PersonaWrite {
  name?: string;
  description: string;
  revision: number;
}

export interface CharacterImportResult {
  character: CharacterInfo;
  warnings: string[];
}

export interface CharacterCardV2 {
  spec: string;
  spec_version: string;
  data: CharacterCardData;
}

export interface CharacterCardData {
  name: string;
  description: string;
  personality: string;
  scenario: string;
  first_mes: string;
  mes_example: string;
}

export interface ContextEntry {
  id: string;
  title: string;
  revision: number;
  reason: string;
}

export interface ContextBudget {
  input_tokens: number;
  input_limit: number;
}

export interface InputLimits {
  message_bytes: number;
  scene_bytes: number;
}

export interface DeletionPreview {
  conversation_count: number;
  reply_count: number;
}

export interface ContextOmission {
  section: string;
  reason: string;
}

export interface ContextSection {
  name: string;
  omitted_message_count?: number;
  source_count?: number;
}

export interface ContextManifest {
  web_mode?: string;
  web_status?: string;
  omitted?: ContextOmission[];
  sections?: ContextSection[];
  budget?: ContextBudget;
  stale?: boolean;
  character_id?: string;
  character_revision?: number;
  mode?: string;
  estimated?: boolean;
  context_epoch?: number;
  worldbook_entries?: ContextEntry[];
  memory_ids?: string[];
}

export interface CharacterStateInfo {
  revision: number;
  label: string;
}

export interface CharacterWrite {
  name: string;
  description: string;
  personality: string;
  scenario: string;
  first_mes: string;
  mes_example: string;
  mode: string;
  is_default: boolean;
  revision?: number;
}

export interface WorldbookWrite {
  name: string;
  scan_depth: number;
  token_budget: number;
  enabled: boolean;
  revision?: number;
}

export interface WorldbookEntryWrite {
  title: string;
  keywords: string[];
  content: string;
  enabled: boolean;
  constant: boolean;
  priority: number;
  revision?: number;
}

export interface SettingsResult {
  memory_enabled: boolean;
}

export interface ModelSettingsResult {
  configured: boolean;
  provider: string;
  model: string;
  can_configure: boolean;
  requires_https: boolean;
}

export interface ApiErrorResult {
  detail?: string;
}
