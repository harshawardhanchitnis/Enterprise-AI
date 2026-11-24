import {
  ChangeDetectionStrategy, Component, ElementRef, afterRenderEffect, computed, effect, inject, input, signal, untracked,
  viewChild,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import type { AnswerMode, Diagram, PassageSummary } from '../../core/api';
import { type ChatMessage, ChatService } from '../../core/chat.service';
import { SessionService } from '../../core/session.service';
import { Answer } from '../../shared/answer';
import { AnswerTrace } from '../../shared/answer-trace';
import { type AnswerParts, parseDiagram, splitAnswer } from '../../shared/answer-parts';
import { FlowDiagram, toMermaid } from '../../shared/flow-diagram';
import { Icon, Mark } from '../../shared/icon';

const MODES = ['hybrid_rerank', 'hybrid', 'vector', 'bm25'];

/** Starting questions for the systems this deployment indexes; the first systems present are offered. */
const SUGGESTIONS: Record<string, { title: string; question: string }[]> = {
  cedarline: [
    { title: 'Main tables', question: 'What are the 10 main tables in the Cedarline dataset, and why do they matter?' },
    { title: 'Sales data flow', question: 'Draw the data flow from source orders to the Completed Net Sales measure in Cedarline.' },
    { title: 'Power BI walkthrough', question: 'Give me the steps to prepare a Power BI presentation from the Cedarline reports.' },
    { title: 'Explain a fact table', question: 'Explain dw.fact_invoice in Cedarline: its grain, sources and what uses it.' },
  ],
  petclinic: [
    { title: 'Validation', question: 'How is a new pet validated before it is saved?' },
    { title: 'Owner data', question: "Which view gives the front desk the owners' phone numbers?" },
  ],
  commerceops: [
    { title: 'Revenue pipeline', question: 'Explain how commerce orders become net revenue in the Commerce Sales report.' },
  ],
  wideworldimporters: [
    { title: 'Warehouse load', question: 'How does the WideWorldImporters ETL load Fact.Sale?' },
  ],
  saleswarehouse: [
    { title: 'Medallion layers', question: 'Explain the bronze, silver and gold layers of the sales data warehouse.' },
  ],
  dagster: [
    { title: 'Forecast pipeline', question: 'How does the Dagster example go from raw orders to the predicted_orders forecast?' },
  ],
};

/** What Copy puts on the clipboard: the answer as written, with its diagram as a Mermaid block (which most editors
 * draw) instead of the raw NODE and EDGE lines the page reads. */
export function copyText(m: Pick<ChatMessage, 'content' | 'diagram'>): string {
  const parts = splitAnswer(m.content);
  if (parts.block === null) return m.content;
  const diagram = m.diagram ?? parseDiagram(parts.block);
  const mermaid = diagram?.nodes.length ? '```mermaid\n' + toMermaid(diagram) + '\n```\n\n' : '';
  return (parts.before.trimEnd() + '\n\n' + mermaid + parts.after).trim() + '\n';
}

@Component({
  selector: 'eai-chat',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FormsModule, RouterLink, Answer, AnswerTrace, FlowDiagram, Icon, Mark],
  templateUrl: './chat.html',
  styleUrl: './chat.scss',
})
export class Chat {
  /** The open conversation, from /c/:id (absent on a new chat). */
  readonly id = input<string | undefined>();
  protected readonly chat = inject(ChatService);
  protected readonly session = inject(SessionService);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);
  protected readonly modes = MODES;
  protected readonly input = signal('');
  protected readonly sourcesOpen = signal<ReadonlySet<number>>(new Set());
  protected readonly drawer = signal<{ index: number; handle: string } | null>(null);
  protected readonly copied = signal<number | null>(null);
  private readonly scroller = viewChild<ElementRef<HTMLElement>>('scroller');
  private readonly box = viewChild<ElementRef<HTMLTextAreaElement>>('box');
  private follow = true;

  protected readonly defaultMode = computed(() => this.session.status()?.retrieval.default_mode ?? 'hybrid_rerank');
  protected readonly settingsOpen = signal(false);
  protected readonly lengths: { id: AnswerMode; label: string; hint: string }[] = [
    { id: 'auto', label: 'Auto', hint: 'Quick for lookups, full for broad, how-to and diagram questions' },
    { id: 'quick', label: 'Quick', hint: 'The direct answer and a few facts, fastest' },
    { id: 'explain', label: 'Full', hint: 'Sections, steps and a diagram for flows' },
  ];
  protected readonly topKs = [4, 6, 8, 12, 16];
  private readonly chosenModel = computed(() => this.chat.models().find((m) => m.id === this.chat.settings().model));
  protected readonly modelLabel = computed(() => {
    const m = this.chosenModel();
    if (!m || m.id === 'default') return (this.session.status()?.llm.model ?? 'Default model');
    return m.label.split(' · ')[0];
  });
  protected readonly lengthLabel = computed(() => this.lengths.find((l) => l.id === this.chat.settings().answerMode)?.label ?? 'Auto');
  protected readonly reasoningAllowed = computed(() => !!this.chosenModel()?.reasoning);
  protected readonly external = computed(() => {
    const m = this.chosenModel();
    return m && !m.local && m.id !== 'default' ? (m.provider === 'gemini' ? 'Google Gemini' : 'OpenRouter') : '';
  });
  protected readonly suggestions = computed(() => {
    const chosen = this.chat.system();
    const systems = chosen && chosen !== 'auto' ? [chosen] : this.session.systems();
    const out = systems.flatMap((s) => (SUGGESTIONS[s] ?? []).map((x) => ({ ...x, system: s })));
    return out.slice(0, 4);
  });
  protected readonly drawerPassage = computed<{ passage: PassageSummary; cited: boolean; message: ChatMessage } | null>(() => {
    const d = this.drawer();
    if (!d) return null;
    const message = this.chat.messages()[d.index];
    const passage = message?.passages?.find((p) => p.handle === d.handle);
    if (!message || !passage) return null;
    return { passage, message, cited: !!message.citations?.cited.some((c) => c.handle === d.handle) };
  });

  constructor() {
    void this.chat.loadModels();
    effect(() => {
      const id = this.id() ?? null;
      untracked(() => {
        this.drawer.set(null);
        this.sourcesOpen.set(new Set());
        void this.chat.open(id);
      });
    });
    // A question handed over from another page (?q=...) is asked once, in a new conversation.
    const q = this.route.snapshot.queryParamMap.get('q');
    if (q) queueMicrotask(() => { this.chat.reset(); this.send(q); });
    afterRenderEffect(() => {
      this.chat.messages();
      const el = this.scroller()?.nativeElement;
      if (el && this.follow) el.scrollTop = el.scrollHeight;
    });
  }

  protected explain(i: number): void {
    this.follow = true;
    void this.chat.explain(i, this.defaultMode());
  }

  protected onScroll(): void {
    const el = this.scroller()?.nativeElement;
    if (el) this.follow = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
  }

  protected send(text = this.input()): void {
    if (!text.trim() || this.chat.busy()) return;
    this.input.set('');
    this.resize();
    this.follow = true;
    const fresh = !this.id();
    void this.chat.send(text, this.defaultMode());
    // The conversation is named before the answer arrives: show it in the address bar at once.
    const conv = this.chat.conversation();
    if (fresh && conv) void this.router.navigate(['/c', conv], { replaceUrl: true });
  }

  protected key(event: KeyboardEvent): void {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      this.send();
    }
  }

  protected resize(): void {
    const el = this.box()?.nativeElement;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = Math.min(el.scrollHeight, 220) + 'px';
  }

  protected splitOf(m: ChatMessage): AnswerParts {
    return splitAnswer(m.content);
  }

  /** The server's checked diagram; else the block read in the page; else none. */
  protected diagramOf(m: ChatMessage, parts: AnswerParts): Diagram | null {
    if (m.streaming) return null;
    if (m.diagram) return m.diagram;
    return parts.block ? parseDiagram(parts.block) : null;
  }

  protected cite(index: number, handle: string): void {
    this.chat.selected.set(index);
    this.chat.highlight.set(handle);
    this.drawer.set({ index, handle });
  }

  protected toggleSources(index: number): void {
    this.sourcesOpen.update((open) => {
      const next = new Set(open);
      if (next.has(index)) next.delete(index); else next.add(index);
      return next;
    });
  }

  protected isCited(m: ChatMessage, handle: string): boolean {
    return !!m.citations?.cited.some((c) => c.handle === handle);
  }

  protected async copy(index: number, m: ChatMessage): Promise<void> {
    try {
      await navigator.clipboard.writeText(copyText(m));
      this.copied.set(index);
      setTimeout(() => this.copied.set(null), 1500);
    } catch {
      /* clipboard blocked */
    }
  }

  protected reviewText(m: ChatMessage): { text: string; cls: string } | null {
    const status = m.citations?.support?.status;
    if (m.citations && !m.citations.valid) return { text: 'Unknown citations', cls: 'bad' };
    if (status === 'supported') return { text: 'Sources checked', cls: 'ok' };
    if (status === 'source_backed' && m.answerMode === 'data') {
      return { text: m.data?.status === 'verified' ? 'Computed from the data · numbers traced' : 'Computed from the data', cls: 'ok' };
    }
    if (status === 'source_backed') return { text: 'Built from indexed definitions', cls: 'ok' };
    if (status === 'unsupported') return { text: 'Some claims need review', cls: 'warn' };
    return null;
  }

  protected seconds(m: ChatMessage): string {
    return m.elapsedMs ? `${(m.elapsedMs / 1000).toFixed(m.elapsedMs < 10_000 ? 1 : 0)} s` : '';
  }

  protected location(p: PassageSummary): string {
    if (p.id.includes('@generated:')) return 'Generated at ingest from the indexed sources';
    return `${p.path} · lines ${p.start_line}–${p.end_line}`;
  }

  protected lineageLink(m: ChatMessage): Record<string, string> {
    const a = m.architecture;
    return a?.target ? { target: a.target } : a?.system ? { system: a.system } : {};
  }
}
