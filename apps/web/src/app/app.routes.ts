import { Routes } from '@angular/router';
import { signedIn, signedOut } from './core/auth.guard';
import { Shell } from './layout/shell';

export const routes: Routes = [
  { path: 'sign-in', canActivate: [signedOut], title: 'Sign in · Enterprise AI Assistant',
    loadComponent: () => import('./pages/sign-in/sign-in').then((m) => m.SignIn) },
  {
    path: '',
    component: Shell,
    canActivate: [signedIn],
    children: [
      // The chat is the home page: a new conversation at /, a saved one at /c/:id. /ask keeps old links working.
      { path: '', pathMatch: 'full', title: 'Enterprise AI Assistant',
        loadComponent: () => import('./pages/chat/chat').then((m) => m.Chat) },
      { path: 'c/:id', title: 'Chat · Enterprise AI Assistant',
        loadComponent: () => import('./pages/chat/chat').then((m) => m.Chat) },
      { path: 'ask', title: 'Enterprise AI Assistant',
        loadComponent: () => import('./pages/chat/chat').then((m) => m.Chat) },
      { path: 'overview', title: 'Overview · Enterprise AI Assistant',
        loadComponent: () => import('./pages/overview/overview').then((m) => m.Overview) },
      { path: 'agents', title: 'Agent team · Enterprise AI Assistant',
        loadComponent: () => import('./pages/agents/agents').then((m) => m.Agents) },
      { path: 'workspaces', title: 'Workspaces · Enterprise AI Assistant',
        loadComponent: () => import('./pages/workspaces/workspaces').then((m) => m.Workspaces) },
      { path: 'workspaces/:id', title: 'Workspace · Enterprise AI Assistant',
        loadComponent: () => import('./pages/workspaces/workspaces').then((m) => m.Workspaces) },
      { path: 'map', title: 'Impact map · Enterprise AI Assistant',
        loadComponent: () => import('./pages/map/map-page').then((m) => m.MapPage) },
      { path: 'flow', title: 'Data flow · Enterprise AI Assistant',
        loadComponent: () => import('./pages/flow/flow-page').then((m) => m.FlowPage) },
      { path: 'lineage', title: 'Estate lineage · Enterprise AI Assistant',
        loadComponent: () => import('./pages/lineage/lineage-page').then((m) => m.LineagePage) },
      { path: 'data', title: 'Data · Enterprise AI Assistant',
        loadComponent: () => import('./pages/data/data-page').then((m) => m.DataPage) },
      { path: 'memory', title: 'Memory · Enterprise AI Assistant',
        loadComponent: () => import('./pages/memory/memory').then((m) => m.Memory) },
    ],
  },
  { path: '**', redirectTo: '' },
];
