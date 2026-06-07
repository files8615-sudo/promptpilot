import sys
sys.path.insert(0, r'c:\Users\omkar\OneDrive\Desktop\Agent_Promte')

from autonomous_runtime import (
    ExecutionBudget, BudgetExhaustedError, sandbox,
    lifecycle_manager, TaskState,
    root_supervisor, ProcessState,
    SagaWorkflow, SagaAction, replay_logger
)

print('--- Testing Bounded Autonomy ---')
b = ExecutionBudget(max_tokens=10)
try:
    b.consume(tokens=15)
except BudgetExhaustedError as e:
    print(f'Budget exhausted correctly: {e}')

print('\n--- Testing Execution Lifecycle ---')
lifecycle_manager.start_task('T1')
lifecycle_manager.create_checkpoint('T1', 1, {'var': 'hello'})
cp = lifecycle_manager.get_latest_checkpoint('T1')
print(f'Checkpoint retrieved: {cp.id}')

# Auto-approved action
res = sandbox.intercept_action('ACT1', 'Read DB', 'LOW')
print(f'LOW risk action approved: {res}')

print('\n--- Testing Supervision ---')
root_supervisor.spawn_child('C1', 'SearchAgent')
root_supervisor.report_child_action('C1', 'hash1', is_error=True)
root_supervisor.report_child_action('C1', 'hash2', is_error=True)
root_supervisor.report_child_action('C1', 'hash3', is_error=True)
root_supervisor.report_child_action('C1', 'hash4', is_error=True)
print(f'State before crash: {root_supervisor.children.get("C1").state.value}')
root_supervisor.report_child_action('C1', 'hash5', is_error=True)
print(f'State after 5 errors: {root_supervisor.children.get("C1").state.value}')

print('\n--- Testing Recovery / Saga ---')
saga = SagaWorkflow('SAGA-1')
# Action 1 succeeds
saga.add_action(SagaAction('A1', 'Create User', lambda: True, lambda: print('A1 Rollback')))
# Action 2 fails
saga.add_action(SagaAction('A2', 'Charge Card', lambda: False, lambda: print('A2 Rollback')))

res = saga.execute_all()
print(f'Saga result: {res}, Status: {saga.status}')

print('\n--- Testing Deterministic Replay ---')
replay_logger.log_action('T1', 1, 'HTTP_GET', {'url': 'google.com'}, seed=42)
replay_logger.replay('T1')
