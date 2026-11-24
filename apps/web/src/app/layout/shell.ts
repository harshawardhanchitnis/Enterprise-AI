import { ChangeDetectionStrategy, Component, computed, effect, inject, signal, untracked } from '@angular/core';
import { NavigationEnd, Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { toSignal } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { DecimalPipe } from '@angular/common';
import { filter, map } from 'rxjs';
import type { HistoryItem } from '../core/api';
import { AgentRunService } from '../core/agent-run.service';
import { ChatService } from '../core/chat.service';
import { SessionService } from '../core/session.service';
import { Icon, Mark } from '../shared/icon';

interface NavItem { path: string; label: string; icon: string; hint: string; memory?: boolean }

/** The tools beside the chat, in the sidebar's Tools section. */
export const NAV: NavItem[] = [
  { path: '/overview', label: 'Overview', icon: 'overview', hint: 'The estate at a glance' },
  { path: '/agents', label: 'Agent team', icon: 'agents', hint: 'Plan, tools, cross-checks and a verifier' },
  { path: '/data', label: 'Data', icon: 'data', hint: 'Verified answers from the sample databases' },
  { path: '/flow', label: 'Data flow', icon: 'layers', hint: "A system's whole data flow, interactive" },
  { path: '/lineage', label: 'Estate lineage', icon: 'lineage', hint: 'Sources, schedules and affected reports' },
  { path: '/map', label: 'Impact map', icon: 'map', hint: 'What breaks if something changes' },
  { path: '/workspaces', label: 'Workspaces', icon: 'workspaces', hint: 'One starting point per audience' },
  { path: '/memory', label: 'Memory', icon: 'memory', hint: 'Profile, glossary, lessons, forget me', memory: true },
];

const DAY = 86_400_000;

/** Conversations grouped the way chat apps do: Today, Yesterday, Previous 7 days, Previous 30 days, Older. */
export function groupByDate(items: HistoryItem[], now = Date.now()): { label: string; items: HistoryItem[] }[] {
  const start = new Date(now);
  start.setHours(0, 0, 0, 0);
  const today = start.getTime();
  const bucket = (t: number) => t >= today ? 'Today' : t >= today - DAY ? 'Yesterday'
    : t >= today - 7 * DAY ? 'Previous 7 days' : t >= today - 30 * DAY ? 'Previous 30 days' : 'Older';
  const order = ['Today', 'Yesterday', 'Previous 7 days', 'Previous 30 days', 'Older'];
  const groups = new Map<string, HistoryItem[]>();
  for (const item of items) {
    const label = bucket(item.updated * 1000);
    groups.set(label, [...(groups.get(label) ?? []), item]);
  }
  return order.filter((l) => groups.has(l)).map((label) => ({ label, items: groups.get(label)! }));
}

/** Two initials from a display name, ignoring a parenthesised note: "Ravi (developer, data)" gives "RA". */
export function initialsOf(name: string): string {
  const words = name.replace(/\([^)]*\)/g, ' ').trim().split(/\s+/).filter((w) => /^[\p{L}\p{N}]/u.test(w));
  const letters = words.length > 1 ? words[0][0] + words[1][0] : (words[0] ?? '').slice(0, 2);
  return letters.toUpperCase() || '?';
}

@Component({
  selector: 'eai-shell',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterOutlet, RouterLink, RouterLinkActive, FormsModule, DecimalPipe, Icon, Mark],
  templateUrl: './shell.html',
  styleUrl: './shell.scss',
})
export class Shell {
  protected readonly session = inject(SessionService);
  protected readonly chat = inject(ChatService);
  private readonly team = inject(AgentRunService);
  private readonly router = inject(Router);
  protected readonly collapsed = signal(false);
  protected readonly mobileOpen = signal(false);
  protected readonly toolsOpen = signal(true);
  protected readonly editing = signal<string | null>(null);
  protected readonly draft = signal('');
  protected readonly confirming = signal<string | null>(null);
  private searchTimer: ReturnType<typeof setTimeout> | null = null;

  protected readonly nav = computed(() => NAV.filter((n) => !n.memory || this.session.memoryOn()));
  private readonly url = toSignal(
    this.router.events.pipe(filter((e) => e instanceof NavigationEnd), map(() => this.router.url)),
    { initialValue: this.router.url },
  );
  /** Chat pages have their own header; tool pages get the top bar. */
  protected readonly onChat = computed(() => /^\/(?:$|\?|c\/|ask)/.test(this.url()));
  protected readonly current = computed(() => {
    const path = '/' + (this.url().split(/[/?#]/)[1] ?? '');
    return NAV.find((n) => n.path === path) ?? { label: 'Chat', path: '/', icon: 'ask', hint: '' };
  });
  protected readonly groups = computed(() => groupByDate(this.chat.list()));
  protected readonly initials = computed(() => {
    return initialsOf(this.session.user()?.display_name ?? (this.session.auth()?.required ? '' : 'You'));
  });

  constructor() {
    // The list loads once the session is known, and again after every answer (ChatService.send).
    effect(() => {
      // untracked: the search box refreshes the list itself (debounced), not through this effect.
      if (this.session.ready()) untracked(() => void this.chat.refreshList());
    });
    // Leaving a page on a phone closes the drawer.
    effect(() => {
      this.url();
      this.mobileOpen.set(false);
    });
  }

  protected newChat(): void {
    this.chat.reset();
    void this.router.navigate(['/']);
  }

  protected search(text: string): void {
    this.chat.query.set(text);
    if (this.searchTimer) clearTimeout(this.searchTimer);
    this.searchTimer = setTimeout(() => void this.chat.refreshList(), 220);
  }

  protected startRename(item: HistoryItem, event: Event): void {
    event.preventDefault();
    event.stopPropagation();
    this.confirming.set(null);
    this.editing.set(item.id);
    this.draft.set(item.title);
  }

  protected async saveRename(id: string): Promise<void> {
    const title = this.draft().trim();
    this.editing.set(null);
    if (title) await this.chat.rename(id, title);
  }

  protected renameKey(event: KeyboardEvent, id: string): void {
    if (event.key === 'Enter') void this.saveRename(id);
    if (event.key === 'Escape') this.editing.set(null);
  }

  protected askDelete(id: string, event: Event): void {
    event.preventDefault();
    event.stopPropagation();
    this.editing.set(null);
    this.confirming.set(id);
  }

  protected async remove(id: string, event: Event): Promise<void> {
    event.preventDefault();
    event.stopPropagation();
    this.confirming.set(null);
    const wasOpen = this.chat.conversation() === id;
    await this.chat.remove(id);
    if (wasOpen) void this.router.navigate(['/']);
  }

  protected cancel(event: Event): void {
    event.preventDefault();
    event.stopPropagation();
    this.confirming.set(null);
  }

  protected signOut(): void {
    this.session.signOut();
    this.chat.reset();
    this.chat.list.set([]);
    this.chat.system.set('');  // the next person starts with every system, not this one's choice
    this.team.forget();  // nor reopens this person's last agent run
    void this.router.navigate(['/sign-in']);
  }
}
