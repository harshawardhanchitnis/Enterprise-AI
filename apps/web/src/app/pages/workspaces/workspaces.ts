import { ChangeDetectionStrategy, Component, computed, effect, inject, input, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import {
  type AiInventory, type ApiRow, type BiModel, type ModelReview, type SchemaObject, type SpringRow,
  fetchAiInventory, fetchApiMap, fetchBiModels, fetchModelReview, fetchSchema, fetchSpringMap,
} from '../../core/api';
import { SessionService } from '../../core/session.service';
import { DataView } from '../../shared/data-view';
import { Icon } from '../../shared/icon';
import { type MapPreset, MapView } from '../../shared/map-view';

type Panel = 'callpaths' | 'spring' | 'ai' | 'api' | 'schema' | 'bi';
interface Audience { id: string; title: string; icon: string; blurb: string; panel: Panel; questions: string[]; dataQuestions?: string[] }

const AUDIENCES: Audience[] = [
  { id: 'software', title: 'Software developers', icon: 'ask', panel: 'callpaths',
    blurb: 'Search the code with file and line citations; follow call paths; see what a change touches.',
    questions: ['Where is a new owner saved, and who calls it?', 'How is a new pet validated before it is saved?'] },
  { id: 'java', title: 'Java developers', icon: 'layers', panel: 'spring',
    blurb: 'The Spring map: endpoint → controller → repository → entity → table, and JPA mappings.',
    questions: ["Which endpoints break if I rename the owner's lastName field?", 'Which Java entity maps to the visits table?'] },
  { id: 'ai', title: 'AI developers', icon: 'sparkle', panel: 'ai',
    blurb: "This assistant's prompts, free models, agents and the tools each may call; MCP access from your IDE.",
    questions: ['Which agent may file a change ticket, and what must happen first?'] },
  { id: 'product', title: 'Product developers', icon: 'link', panel: 'api',
    blurb: 'The REST API from its OpenAPI spec, the schemas it uses, and the code endpoints behind each path.',
    questions: ['What would adding a cancel-visit option touch?', 'Which operations return an Owner?'] },
  { id: 'data', title: 'Data engineers and DBAs', icon: 'data', panel: 'schema',
    blurb: 'Schema explorer, SQL and ETL lineage, schema-change impact, and read-only questions on the sample data.',
    questions: ['What loads the Sales.Orders table, and when does it run?'],
    dataQuestions: ['How many orders were placed in each month of 2016?', 'Which supplier supplies the most stock items?'] },
  { id: 'bi', title: 'BI developers and analysts', icon: 'overview', panel: 'bi',
    blurb: 'Power BI models: tables and their sources, measures and their DAX, visuals and their fields; verified numbers.',
    questions: ['Which reports use owners.telephone, and how is Owners Without Phone calculated?'],
    dataQuestions: ['What were invoiced sales by customer category in 2016?', 'Which pet types have had visits, and how many?'] },
];

/** Audience workspaces: one entry point per audience, each built on the same graph, tools and agents. */
@Component({
  selector: 'eai-workspaces',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FormsModule, RouterLink, DataView, Icon, MapView],
  templateUrl: './workspaces.html',
  styleUrl: './workspaces.scss',
})
export class Workspaces {
  /** The route's :id (bound by the router). */
  readonly id = input<string>();
  protected readonly session = inject(SessionService);
  private readonly router = inject(Router);
  protected readonly audiences = AUDIENCES;
  protected readonly audience = computed(() => AUDIENCES.find((a) => a.id === this.id()) ?? null);

  protected readonly spring = signal<SpringRow[] | null>(null);
  protected readonly api = signal<ApiRow[] | null>(null);
  protected readonly ai = signal<AiInventory | null>(null);
  protected readonly bi = signal<BiModel[] | null>(null);
  protected readonly modelReviews = signal<Record<string, ModelReview>>({});
  protected readonly reviewingModel = signal('');
  protected readonly error = signal<string | null>(null);
  protected readonly preset = signal<MapPreset | null>(null);
  protected readonly schemaSystem = signal('');
  protected readonly schema = signal<SchemaObject[]>([]);
  protected readonly schemaFilter = signal('');
  protected readonly shownSchema = computed(() =>
    this.schema().filter((o) => o.name.includes(this.schemaFilter().toLowerCase())).slice(0, 80));
  protected readonly callPaths: MapPreset = { query: 'OwnerController.processFindForm', mode: 'dependencies', layers: ['code', 'data'] };

  constructor() {
    effect(() => {
      const a = this.audience();
      this.preset.set(null);
      this.error.set(null);
      if (!a) return;
      const fail = (e: unknown) => this.error.set(String(e));
      if (a.panel === 'spring' && !this.spring()) fetchSpringMap().then((r) => this.spring.set(r.rows)).catch(fail);
      if (a.panel === 'api' && !this.api()) fetchApiMap().then((r) => this.api.set(r.rows)).catch(fail);
      if (a.panel === 'ai' && !this.ai()) fetchAiInventory().then((r) => this.ai.set(r)).catch(fail);
      if (a.panel === 'bi' && !this.bi()) fetchBiModels().then((r) => this.bi.set(r.models)).catch(fail);
    });
    effect(() => {
      const systems = this.session.systems();
      if (!this.schemaSystem() && systems.length) {
        this.schemaSystem.set(systems.includes('wideworldimporters') ? 'wideworldimporters' : systems[0]);
      }
    });
    effect(() => {
      const system = this.schemaSystem();
      if (this.audience()?.panel === 'schema' && system) {
        fetchSchema(system).then((r) => this.schema.set(r.objects)).catch(() => this.schema.set([]));
      }
    });
  }

  protected ask(question: string): void {
    void this.router.navigate(['/ask'], { queryParams: { q: question } });
  }

  protected show(preset: MapPreset): void {
    this.preset.set(preset);
    queueMicrotask(() => document.getElementById('ws-map')?.scrollIntoView({ behavior: 'smooth', block: 'start' }));
  }

  protected async reviewModel(model: string): Promise<void> {
    this.reviewingModel.set(model);
    this.error.set(null);
    try {
      const result = await fetchModelReview(model);
      this.modelReviews.update((reviews) => ({ ...reviews, [model]: result }));
    } catch (error) {
      this.error.set(String(error));
    } finally {
      this.reviewingModel.set('');
    }
  }

  protected measureName(m: string): string {
    return m.replace(/^\[|\]$/g, '');
  }
}
