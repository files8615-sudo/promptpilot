from __future__ import annotations

from datetime import datetime, timezone

from prompt_intelligence_engine.app.core.config import AppConfig
from prompt_intelligence_engine.app.domain.models import PipelineResult, PromptRequest
from prompt_intelligence_engine.app.services.context_service import ContextService
from prompt_intelligence_engine.app.services.evaluator_service import EvaluatorService
from prompt_intelligence_engine.app.services.execution_service import ExecutionService
from prompt_intelligence_engine.app.services.optimizer import IterativePromptOptimizer
from prompt_intelligence_engine.app.services.intent_service import IntentService
from prompt_intelligence_engine.app.services.memory_service import MemoryService
from prompt_intelligence_engine.app.services.optimizer_service import OptimizerService
from prompt_intelligence_engine.app.services.prompt_builder_service import PromptBuilderService
from prompt_intelligence_engine.app.services.prompt_refiner import PromptRefiner
from prompt_intelligence_engine.app.services.task_graph_service import TaskGraphService
from prompt_intelligence_engine.app.services.dynamic_optimizer import DynamicOptimizer
from prompt_intelligence_engine.app.core.logging import get_logger
from telemetry import start_span
from metrics import observe_request_duration, observe_llm_call, increment_optimization_iteration, set_prompt_score


logger = get_logger("orchestrator")


class PromptIntelligenceOrchestrator:
    def __init__(
        self,
        config: AppConfig,
        intent_service: IntentService,
        task_graph_service: TaskGraphService,
        context_service: ContextService,
        prompt_builder_service: PromptBuilderService,
        execution_service: ExecutionService,
        evaluator_service: EvaluatorService,
        optimizer_service: OptimizerService,
        memory_service: MemoryService,
        provider_factory,
        dynamic_optimizer: DynamicOptimizer | None = None,
        prompt_refiner: PromptRefiner | None = None,
        iterative_optimizer: IterativePromptOptimizer | None = None,
    ) -> None:
        self._config = config
        self._intent_service = intent_service
        self._task_graph_service = task_graph_service
        self._context_service = context_service
        self._prompt_builder_service = prompt_builder_service
        self._execution_service = execution_service
        self._evaluator_service = evaluator_service
        self._optimizer_service = optimizer_service
        self._memory_service = memory_service
        self._provider_factory = provider_factory
        # allow injection or create a default optimizer
        self._dynamic_optimizer = dynamic_optimizer or DynamicOptimizer(self._config)
        self._prompt_refiner = prompt_refiner or PromptRefiner()
        self._iterative_optimizer = iterative_optimizer or IterativePromptOptimizer(self._config, self._evaluator_service, self._prompt_refiner)

    async def run(self, request: PromptRequest) -> PipelineResult:
        # Stage: intent analysis
        with start_span("intent_analysis", request_id=request.request_id, tenant=request.tenant_id):
            t0 = datetime.now()
            intent = await self._intent_service.analyze(request)
            duration = (datetime.now() - t0).total_seconds()
            observe_request_duration("intent_analysis", duration)

        # Stage: task graph construction
        with start_span("task_graph_build", request_id=request.request_id, tenant=request.tenant_id):
            t0 = datetime.now()
            task_graph = await self._task_graph_service.build(intent)
            duration = (datetime.now() - t0).total_seconds()
            observe_request_duration("task_graph_build", duration)
        # Stage: context collection
        with start_span("context_collection", request_id=request.request_id, tenant=request.tenant_id):
            t0 = datetime.now()
            context = await self._context_service.collect(request, intent, task_graph)
            duration = (datetime.now() - t0).total_seconds()
            observe_request_duration("context_collection", duration)
        provider = self._provider_factory.resolve_execution_provider(request.provider_preference)
        model = self._provider_factory.resolve_execution_model(provider.provider_name)

        # Stage: prompt building
        with start_span("prompt_build", request_id=request.request_id, tenant=request.tenant_id):
            t0 = datetime.now()
            bundle = await self._prompt_builder_service.build(request, intent, task_graph, context, provider.provider_name, model)
            duration = (datetime.now() - t0).total_seconds()
            observe_request_duration("prompt_build", duration)

        # Dynamic optimization: consult budget and possibly reduce iterations / compress context
        try:
            actions = await self._dynamic_optimizer.assess(request, bundle)
            if actions:
                # apply model downgrade
                if actions.get("downgrade_to"):
                    bundle = bundle.model_copy(update={"model": actions.get("downgrade_to")})
                # compress messages if requested
                if actions.get("compress_to_tokens"):
                    compressed = self._dynamic_optimizer.compress_messages(bundle.messages, actions.get("compress_to_tokens"))
                    bundle = bundle.model_copy(update={"messages": compressed})
                # set an override in request metadata for max iterations
                if actions.get("max_iterations"):
                    request.metadata["max_execution_iterations"] = actions.get("max_iterations")
        except Exception:
            logger.exception("Dynamic optimization assessment failed; proceeding without changes")

        # Stage: iterative optimization (execute -> evaluate -> refine loop)
        with start_span("iterative_optimization", request_id=request.request_id, tenant=request.tenant_id):
            t0 = datetime.now()
            # use metadata override for max_iterations and optional cost limit
            max_iters = request.metadata.get("max_execution_iterations", None)
            cost_limit = request.metadata.get("cost_limit_usd", None)

            # prepare execute_fn wrapper
            async def _execute_fn(bndl: "PromptBundle"):
                return await self._execution_service.execute(bndl)

            opt_result = await self._iterative_optimizer.optimize(request, bundle, _execute_fn, max_iterations=max_iters, cost_limit_usd=cost_limit)
            duration = (datetime.now() - t0).total_seconds()
            observe_request_duration("iterative_optimization", duration)

            # increment optimization iterations metric for each recorded iteration
            for _r in opt_result.get("history", []):
                try:
                    increment_optimization_iteration(request.request_id)
                except Exception:
                    pass

            # derive execution, evaluation, optimization objects from opt_result
            execution = opt_result.get("last_execution")
            final_bundle = opt_result.get("final_bundle")
            history = opt_result.get("history", [])
            # build EvaluationResult and OptimizationResult models
            from prompt_intelligence_engine.app.domain.models import EvaluationResult, OptimizationResult

            if history:
                last = history[-1]
                final_score_pct = float(last.get("score", 0.0))
            else:
                final_score_pct = 0.0

            final_score = final_score_pct / 100.0
            evaluation = EvaluationResult(score=final_score, reasons=last.get("issues", []) if history else [], passed=(final_score >= self._config.evaluation_threshold))
            optimization = OptimizationResult(optimized_prompt=(final_bundle.user_prompt if final_bundle else bundle.user_prompt), revision_notes=(last.get("improvements", []) if history else []), final_score=final_score)
            # ensure bundle points to final bundle
            bundle = final_bundle or bundle

        result = PipelineResult(
            request_id=request.request_id,
            intent=intent,
            task_graph=task_graph,
            context=context,
            prompt_bundle=bundle,
            execution=execution,
            evaluation=evaluation,
            optimization=optimization,
            memory_written=False,
            timestamp=datetime.now(timezone.utc).isoformat(),
        )

        memory_written = await self._memory_service.persist(request.tenant_id, request.user_id, result, request.prompt)
        return result.model_copy(update={"memory_written": memory_written})