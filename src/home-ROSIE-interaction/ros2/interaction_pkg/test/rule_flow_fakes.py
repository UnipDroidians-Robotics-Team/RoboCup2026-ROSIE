"""Terminal-success fixtures for tests focused on later mission stages.

Door/crowd waiting, failure and cancellation are covered separately with delayed
results in test_interaction_rule_flow.py.
"""
class ConfirmedAction:
    def send_request(self, *args, on_finished=None, **kwargs):
        on_finished(True)
        return True

    def is_active(self):
        return False

    def cancel_current(self):
        return False
