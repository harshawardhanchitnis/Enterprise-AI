import { Injectable, computed, signal } from '@angular/core';
import {
  type AnswerCoverage, type Citations, type EvidenceDiscovery, type GuardReport, type MemoryUse,
  type PassageSummary, type Scope, streamChat,
} from './api';

export interface ChatMessage {
  role: 'user' | 'assistant';
  content: string;
  passages?: PassageSummary[];
  citations?: Citations;
  architecture?: { system: string; target?: string } | null;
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

/** The Ask conversation. A service, so the conversation survives a visit to another page. */
@Injectable({ providedIn: 'root' })
export class ChatService {
  readonly messages = signal<ChatMessage[]>([]);
  readonly conversation = signal<string | null>(null); // the server's memory of this conversation
  readonly mode = signal<string | null>(null); // null: the server's default
  readonly system = signal(''); // '' = every system, 'auto' = let the router guess
  readonly selected = signal<number | null>(null);
  readonly highlight = signal<string | null>(null);
  readonly busy = computed(() => this.messages().some((m) => m.streaming));
  private abort: AbortController | null = null;

  private update(idx: number, patch: Partial<ChatMessage> | ((m: ChatMessage) => Partial<ChatMessage>)): void {
    this.messages.update((all) => all.map((m, i) => (i === idx ? { ...m, ...(typeof patch === 'function' ? patch(m) : patch) } : m)));
  }

  async send(question: string, defaultMode: string): Promise<void> {
    const q = question.trim();
    if (!q || this.busy()) return;
    const history = this.messages().filter((m) => !m.streaming && !m.error).map((m) => ({ role: m.role, content: m.content }));
    const idx = this.messages().length + 1;
    this.messages.update((all) => [...all, { role: 'user', content: q }, { role: 'assistant', content: '', streaming: true }]);
    this.selected.set(idx);
    this.highlight.set(null);
    const controller = new AbortController();
    this.abort = controller;
    const system = this.system();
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
              citations: d.citations, architecture: d.architecture, scope: d.scope ?? m.scope,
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
    }
  }

  stop(): void {
    this.abort?.abort();
  }

  reset(): void {
    this.messages.set([]);
    this.conversation.set(null);
    this.selected.set(null);
    this.highlight.set(null);
  }
}
