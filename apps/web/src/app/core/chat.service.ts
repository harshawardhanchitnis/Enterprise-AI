import { Injectable, computed, signal } from '@angular/core';
import {
  type AnswerCoverage, type AnswerMode, type Citations, type DataResult, type Diagram, type EvidenceDiscovery,
  type GuardReport, type HistoryItem, type MemoryUse, type ModelChoice, type PassageSummary, type Scope,
  type StoredMessage, deleteChat, fetchChat, fetchHistory, fetchModels, rateAnswer, renameChat, streamChat,
} from './api';

/** The person's answer settings, kept in this browser (a convenience, never shared). */
export interface ChatSettings {
  model: string; // an ID from /api/models; 'default' = the configured model
  answerMode: AnswerMode;
  think: boolean;
  topK: number | null; // null = the server's default
}
const SETTINGS_KEY = 'eai.chat.settings';
const DEFAULT_SETTINGS: ChatSettings = { model: 'default', answerMode: 'auto', think: false, topK: null };

function loadSettings(): ChatSettings {
  try {
    return { ...DEFAULT_SETTINGS, ...JSON.parse(localStorage.getItem(SETTINGS_KEY) ?? '{}') };
  } catch {
    return { ...DEFAULT_SETTINGS };
  }
}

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
  answerMode?: AnswerMode | 'data' | null;
  reviewing?: boolean; // the answer is shown; its source review is still running
  corrected?: boolean; // the review found a serious problem and the answer was corrected once
  data?: DataResult;
  question?: string; // the question this answer replies to (for "Explain more")
  feedback?: 'up' | 'down' | null; // the user's thumbs up or down on this answer
  cached?: boolean; // a saved answer to the same first question, given again without model calls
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
    error: meta.error, answerMode: meta.answer_mode, data: meta.data, coverage: meta.coverage,
    feedback: m.feedback ?? null, cached: !!meta.cached,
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
  readonly settings = signal<ChatSettings>(loadSettings());
  readonly models = signal<ModelChoice[]>([]);

  readonly list = signal<HistoryItem[]>([]);
  readonly listError = signal('');
  readonly loading = signal(false);
  readonly query = signal('');
  private abort: AbortController | null = null;
  private opened = 0; // guards against a slow load replacing a newer one

  private update(idx: number, patch: Partial<ChatMessage> | ((m: ChatMessage) => Partial<ChatMessage>)): void {
    this.messages.update((all) => all.map((m, i) => (i === idx ? { ...m, ...(typeof patch === 'function' ? patch(m) : patch) } : m)));
  }

  setSettings(patch: Partial<ChatSettings>): void {
    this.settings.update((s) => ({ ...s, ...patch }));
    try {
      localStorage.setItem(SETTINGS_KEY, JSON.stringify(this.settings()));
    } catch {
      /* private mode: settings last for this visit */
    }
  }

  async loadModels(): Promise<void> {
    try {
      const { models } = await fetchModels();
      this.models.set(models);
      const chosen = models.find((m) => m.id === this.settings().model);
      if (!chosen || !chosen.available) this.setSettings({ model: 'default' });
    } catch {
      this.models.set([]);
    }
  }

  /** The quick answer at index i, asked again in full. */
  /** Thumbs up or down on an answer; choosing the same thumb again clears it. Undone if saving fails. */
  async rate(index: number, rating: 'up' | 'down'): Promise<void> {
    const all = this.messages();
    const m = all[index];
    const conversation = this.conversation();
    if (!m || m.role !== 'assistant' || !conversation) return;
    const previous = m.feedback ?? null;
    const next = previous === rating ? null : rating;
    const turn = all.slice(0, index + 1).filter((x) => x.role === 'assistant').length;
    const question = m.question ?? [...all.slice(0, index)].reverse().find((x) => x.role === 'user')?.content ?? '';
    this.update(index, { feedback: next });
    try {
      await rateAnswer({
        conversation_id: conversation, turn, rating: next, question: question || '(no question)', answer: m.content,
        model: m.model, systems: m.scope?.systems ?? undefined,
      });
    } catch {
      this.update(index, { feedback: previous });
    }
  }

  async explain(i: number, defaultMode: string): Promise<string | null> {
    const q = this.messages()[i]?.question;
    return q ? this.send(q, defaultMode, 'explain') : this.conversation();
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

  async send(question: string, defaultMode: string, answerMode?: AnswerMode): Promise<string | null> {
    const q = question.trim();
    if (!q || this.busy()) return this.conversation();
    const history = this.messages().filter((m) => !m.streaming && !m.error).map((m) => ({ role: m.role, content: m.content }));
    const idx = this.messages().length + 1;
    const shown = answerMode === 'explain' ? `Explain in more depth: ${q}` : q;
    this.messages.update((all) => [...all, { role: 'user', content: shown },
                                   { role: 'assistant', content: '', streaming: true, question: q }]);
    if (!this.title()) this.title.set(q.length > 80 ? q.slice(0, 79) + '…' : q);
    this.selected.set(idx);
    this.highlight.set(null);
    const controller = new AbortController();
    this.abort = controller;
    const system = this.system();
    const settings = this.settings();
    // The page names a new conversation itself, so even a stopped first answer stays in the same conversation.
    if (!this.conversation()) this.conversation.set(newConversationId());
    try {
      await streamChat(
        {
          query: q, history, mode: this.mode() ?? defaultMode,
          systems: system && system !== 'auto' ? [system] : undefined,
          auto_scope: system === 'auto',
          conversation_id: this.conversation() ?? undefined,
          model: settings.model === 'default' ? undefined : settings.model,
          answer_mode: answerMode ?? settings.answerMode,
          think: settings.think || undefined,
          top_k: settings.topK ?? undefined,
        },
        {
          onRetrieval: (d) => this.update(idx, {
            passages: d.passages, mode: d.mode, addedTerms: d.added_terms, scope: d.scope,
            discovery: d.discovery, coverage: d.coverage,
          }),
          onToken: (t) => this.update(idx, (m) => ({ content: m.content + t })),
          onAnswer: (d) => this.update(idx, {
            content: d.final_text, citations: d.citations, diagram: d.diagram, coverage: d.coverage, model: d.model,
            answerMode: d.answer_mode, elapsedMs: d.elapsed_ms, data: d.data, streaming: false, reviewing: !!d.reviewing,
          }),
          onDone: (d) => {
            if (d.conversation_id) this.conversation.set(d.conversation_id);
            this.update(idx, (m) => ({
              corrected: !m.streaming && !!d.final_text && d.final_text !== m.content,
              reviewing: false, answerMode: d.answer_mode ?? m.answerMode, data: d.data ?? m.data,
              citations: d.citations, architecture: d.architecture, diagram: d.diagram, scope: d.scope ?? m.scope,
              discovery: d.discovery ?? m.discovery, coverage: d.coverage ?? m.coverage,
              model: d.model, elapsedMs: d.elapsed_ms,
              streaming: false, guard: d.guard,
              memory: d.memory, blocked: d.blocked, content: d.final_text ?? m.content, cached: !!d.cached,
            }));
          },
          onError: (e) => this.update(idx, { error: e, streaming: false }),
        },
        controller.signal,
      );
      this.update(idx, (m) => (m.streaming || m.reviewing ? { streaming: false, reviewing: false } : {}));
    } catch (err) {
      if ((err as Error).name === 'AbortError') this.update(idx, (m) => (m.reviewing ? { reviewing: false } : { streaming: false, stopped: true }));
      else this.update(idx, { streaming: false, reviewing: false, error: String(err) });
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
