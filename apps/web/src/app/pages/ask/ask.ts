import {
  ChangeDetectionStrategy, Component, ElementRef, afterRenderEffect, computed, effect, inject, signal, viewChild,
} from '@angular/core';
import { JsonPipe } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute } from '@angular/router';
import { type ChatMessage, ChatService } from '../../core/chat.service';
import { SessionService } from '../../core/session.service';
import { Answer } from '../../shared/answer';
import { Icon, Mark } from '../../shared/icon';
import { AnswerTrace } from '../../shared/answer-trace';
import { LineageView } from '../../shared/lineage-view';
import { SourceCard } from '../../shared/source-card';

const MODES = ['hybrid_rerank', 'hybrid', 'vector', 'bm25'];
const EXAMPLES = [
  'Where is a new owner saved?',
  "Which view gives the front desk the owners' phone numbers?",
  'How is a new pet validated before it is saved?',
  'Which Java entity maps to the visits table?',
];

@Component({
  selector: 'eai-ask',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FormsModule, JsonPipe, Answer, AnswerTrace, LineageView, Icon, Mark, SourceCard],
  templateUrl: './ask.html',
  styleUrl: './ask.scss',
})
export class Ask {
  protected readonly chat = inject(ChatService);
  protected readonly session = inject(SessionService);
  private readonly route = inject(ActivatedRoute);
  protected readonly modes = MODES;
  protected readonly examples = EXAMPLES;
  protected readonly input = signal('');
  private readonly end = viewChild<ElementRef<HTMLElement>>('end');
  private readonly sourcesPanel = viewChild<ElementRef<HTMLElement>>('sources');

  protected readonly defaultMode = computed(() => this.session.status()?.retrieval.default_mode ?? 'hybrid_rerank');
  protected readonly current = computed<ChatMessage | undefined>(() => {
    const i = this.chat.selected();
    return i === null ? undefined : this.chat.messages()[i];
  });
  protected readonly cited = computed(() => new Set(this.current()?.citations?.cited.map((c) => c.handle) ?? []));

  constructor() {
    // A question handed over from a workspace (?q=...) is asked once.
    const q = this.route.snapshot.queryParamMap.get('q');
    if (q) queueMicrotask(() => this.send(q));
    afterRenderEffect(() => {
      this.chat.messages();
      this.end()?.nativeElement.scrollIntoView({ behavior: 'smooth', block: 'end' });
    });
    effect(() => {
      const h = this.chat.highlight();
      if (!h) return;
      queueMicrotask(() => this.sourcesPanel()?.nativeElement.querySelector(`[data-handle="${h}"]`)
        ?.scrollIntoView({ behavior: 'smooth', block: 'nearest' }));
    });
  }

  protected send(text = this.input()): void {
    if (!text.trim() || this.chat.busy()) return;
    this.input.set('');
    void this.chat.send(text, this.defaultMode());
  }

  protected key(event: KeyboardEvent): void {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      this.send();
    }
  }

  protected cite(index: number, handle: string): void {
    this.chat.selected.set(index);
    this.chat.highlight.set(handle);
  }

  protected memoryText(m: ChatMessage): string {
    const mem = m.memory;
    if (!mem) return '';
    return [
      mem.turns > 0 && `${mem.turns} earlier turn${mem.turns > 1 ? 's' : ''}`,
      mem.summary && 'summary',
      mem.profile && 'your profile',
      mem.glossary.length > 0 && `glossary (${mem.glossary.join(', ')})`,
      mem.lessons > 0 && `${mem.lessons} lesson${mem.lessons > 1 ? 's' : ''}`,
    ].filter(Boolean).join(', ');
  }

  protected guardText(m: ChatMessage): string {
    return (m.guard?.content ?? []).map((f) => f.detail).join('\n');
  }
}
