import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { NavigationEnd, Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { toSignal } from '@angular/core/rxjs-interop';
import { filter, map } from 'rxjs';
import { SessionService } from '../core/session.service';
import { DecimalPipe } from '@angular/common';
import { Icon, Mark } from '../shared/icon';

interface NavItem { path: string; label: string; icon: string; hint: string; memory?: boolean }

export const NAV: NavItem[] = [
  { path: '/overview', label: 'Overview', icon: 'overview', hint: 'The estate at a glance' },
  { path: '/ask', label: 'Ask', icon: 'ask', hint: 'Cited answers about code, data and reports' },
  { path: '/agents', label: 'Agent team', icon: 'agents', hint: 'Plan, tools, cross-checks and a verifier' },
  { path: '/workspaces', label: 'Workspaces', icon: 'workspaces', hint: 'One starting point per audience' },
  { path: '/map', label: 'Impact map', icon: 'map', hint: 'What breaks if something changes' },
  { path: '/lineage', label: 'Estate lineage', icon: 'lineage', hint: 'Sources, schedules and affected reports' },
  { path: '/data', label: 'Data', icon: 'data', hint: 'Verified answers from the sample databases' },
  { path: '/memory', label: 'Memory', icon: 'memory', hint: 'Profile, glossary, lessons, forget me', memory: true },
];

@Component({
  selector: 'eai-shell',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterOutlet, RouterLink, RouterLinkActive, DecimalPipe, Icon, Mark],
  templateUrl: './shell.html',
  styleUrl: './shell.scss',
})
export class Shell {
  protected readonly session = inject(SessionService);
  private readonly router = inject(Router);
  protected readonly collapsed = signal(false);

  protected readonly nav = computed(() => NAV.filter((n) => !n.memory || this.session.memoryOn()));
  private readonly url = toSignal(
    this.router.events.pipe(filter((e) => e instanceof NavigationEnd), map(() => this.router.url)),
    { initialValue: this.router.url },
  );
  protected readonly current = computed(() => {
    const path = '/' + (this.url().split(/[/?#]/)[1] ?? '');
    return NAV.find((n) => n.path === path) ?? NAV[0];
  });
  protected readonly initials = computed(() => {
    const name = this.session.user()?.display_name ?? '';
    return name.split(/\s+/).map((p) => p[0]).join('').slice(0, 2).toUpperCase() || '?';
  });

  protected signOut(): void {
    this.session.signOut();
    void this.router.navigate(['/sign-in']);
  }
}
