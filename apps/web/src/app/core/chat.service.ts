import { Injectable, computed, signal } from '@angular/core';
import {
  type AnswerCoverage, type Citations, type Diagram, type EvidenceDiscovery, type GuardReport, type HistoryItem,
  type MemoryUse, type PassageSummary, type Scope, type StoredMessage, deleteChat, fetchChat, fetchHistory, renameChat,
  streamChat,
} from './api';

export interface ChatMessage {
  role: 'user' | 'assistant';
  content: string;
  passages?: PassageSummary[];
  citations?: Citations;
  architecture?: { system: string; target?: string } | null;
  diagram?: Diagram | null;
  discovery?: EvidenceDiscovery;
  coverage?: AnswerCoverage;
  mode?: string;
  addedTerms?: string[];
  scope?: Scope;
  model?: string;
  elapsedMs?: number;
  guard?: GuardReport | null;
  memory?: MemoryUse | null;
  blocked?: boolean;
  streaming?: boolean;
  stopped?: boolean;
  error?: string;
}

export function newConversationId(): string {
  const random = globalThis.crypto?.randomUUID?.() ?? `${Date.now().toString(16)}${Math.random().toString(16).slice(2)}`;
  return random.replace(/-/g, '').slice(0, 16);
}

/** A saved message as the page shows it: the stored answer with its sources, citations and diagram. */
export function fromStored(m: StoredMessage): ChatMessage {
  if (m.role === 'user') return { role: 'user', content: m.content };
  const meta = m.meta ?? {};
  return {
    role: 'assistant', content: m.content, passages: meta.passages, citations: meta.citations, diagram: meta.diagram,
    architecture: meta.architecture, model: meta.model, elapsedMs: meta.elapsed_ms, scope: meta.scope,
    mode: meta.mode, guard: meta.guard, memory: meta.memory, blocked: meta.blocked, stopped: meta.stopped,
    error: meta.error,
  };
}

/**
 * The open conversation and the list of saved ones. A service, so the conversation survives a visit to
 * another page. The server saves every turn; the list in the sidebar reads it back.
 */
@Injectable({ providedIn: 'root' })
export class ChatService {
  readonly messages = signal<ChatMessage[]>([]);
  readonly conversation = signal<string | null>(null); // the open conversation's ID (history and memory)
  readonly title = signal<string>('');
  readonly mode = signal<string | null>(null); // null: the server's default
  readonly system = signal(''); // '' = every system, 'auto' = let the router guess
  readonly selected = signal<number | null>(null);
  readonly highlight = signal<string | null>(null);
  readonly busy = computed(() => this.messages().some((m) => m.streaming));

  readonly list = signal<HistoryItem[]>([]);
  readonly listError = signal('');
  readonly loading = signal(false);
  readonly query = signal('');
  private abort: AbortController | null = null;
  private opened = 0; // guards against a slow load replacing a newer one

  private update(idx: number, patch: Partial<ChatMessage> | ((m: ChatMessage) => Partial<ChatMessage>)): void {
    this.messages.update((all) => all.map((m, i) => (i === idx ? { ...m, ...(typeof patch === 'function' ? patch(m) : patch) } : m)));
  }

  async refreshList(): Promise<void> {
    try {
      this.list.set(await fetchHistory(this.query().trim()));
      this.listError.set('');
    } catch (err) {
      this.listError.set(String(err));
    }
  }

  /** Open a saved conversation; null starts a new one. */
  async open(id: string | null): Promise<void> {
    if (id === this.conversation() && (id === null || this.messages().length)) return;
    this.stop();
    const ticket = ++this.opened;
    this.selected.set(null);
    this.highlight.set(null);
    if (id === null) {
      this.messages.set([]);
      this.conversation.set(null);
      this.title.set('');
      return;
    }
    this.loading.set(true);
    try {
      const conv = await fetchChat(id);
      if (ticket !== this.opened) return;
      this.conversation.set(conv.id);
      this.title.set(conv.title);
      const msgs = conv.messages.map(fromStored);
      this.messages.set(msgs);
      const last = msgs.map((m) => m.role).lastIndexOf('assistant');
      this.selected.set(last >= 0 ? last : null);
    } catch (err) {
      if (ticket !== this.opened) return;
      this.conversation.set(null);
      this.messages.set([{ role: 'assistant', content: '', error: `This conversation could not be opened (${err}).` }]);
    } finally {
      if (ticket === this.opened) this.loading.set(false);
    }
  }

  async remove(id: string): Promise<void> {
    await deleteChat(id);
    this.list.update((all) => all.filter((c) => c.id !== id));
    if (this.conversation() === id) await this.open(null);
  }

  async rename(id: string, title: string): Promise<void> {
    const t = title.trim();
    if (!t) return;
    await renameChat(id, t);
    this.list.update((all) => all.map((c) => (c.id === id ? { ...c, title: t } : c)));
    if (this.conversation() === id) this.title.set(t);
  }

  async send(question: string, defaultMode: string): Promise<string | null> {
    const q = question.trim();
    if (!q || this.busy()) return this.conversation();
    const history = this.messages().filter((m) => !m.streaming && !m.error).map((m) => ({ role: m.role, content: m.content }));
    const idx = this.messages().length + 1;
    this.messages.update((all) => [...all, { role: 'user', content: q }, { role: 'assistant', content: '', streaming: true }]);
    if (!this.title()) this.title.set(q.length > 80 ? q.slice(0, 79) + '…' : q);
    this.selected.set(idx);
    this.highlight.set(null);
    const controller = new AbortController();
    this.abort = controller;
    const system = this.system();
    // The page names a new conversation itself, so even a stopped first answer stays in the same conversation.
    if (!this.conversation()) this.conversation.set(newConversationId());
    try {
      await streamChat(
        {
          query: q, history, mode: this.mode() ?? defaultMode,
          systems: system && system !== 'auto' ? [system] : undefined,
          auto_scope: system === 'auto',
          conversation_id: this.conversation() ?? undefined,
        },
        {
          onRetrieval: (d) => this.update(idx, {
            passages: d.passages, mode: d.mode, addedTerms: d.added_terms, scope: d.scope,
            discovery: d.discovery, coverage: d.coverage,
          }),
          onToken: (t) => this.update(idx, (m) => ({ content: m.content + t })),
          onDone: (d) => {
            if (d.conversation_id) this.conversation.set(d.conversation_id);
            this.update(idx, (m) => ({
              citations: d.citations, architecture: d.architecture, diagram: d.diagram, scope: d.scope ?? m.scope,
              discovery: d.discovery ?? m.discovery, coverage: d.coverage ?? m.coverage,
              model: d.model, elapsedMs: d.elapsed_ms,
              streaming: false, guard: d.guard,
              memory: d.memory, blocked: d.blocked, content: d.final_text ?? m.content,
            }));
          },
          onError: (e) => this.update(idx, { error: e, streaming: false }),
        },
        controller.signal,
      );
      this.update(idx, (m) => (m.streaming ? { streaming: false } : {}));
    } catch (err) {
      if ((err as Error).name === 'AbortError') this.update(idx, { streaming: false, stopped: true });
      else this.update(idx, { streaming: false, error: String(err) });
    } finally {
      void this.refreshList();
    }
    return this.conversation();
  }

  stop(): void {
    this.abort?.abort();
  }

  reset(): void {
    this.stop();
    this.messages.set([]);
    this.conversation.set(null);
    this.title.set('');
    this.selected.set(null);
    this.highlight.set(null);
  }
}
