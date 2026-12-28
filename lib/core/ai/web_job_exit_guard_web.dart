abstract class WebJobExitGuardHandle {
  void updateJobId(String jobId);
  void dispose();
}

class _NoopWebJobExitGuardHandle implements WebJobExitGuardHandle {
  const _NoopWebJobExitGuardHandle();

  @override
  void updateJobId(String jobId) {}

  @override
  void dispose() {}
}

/// Background-continue mode: closing/refreshing the tab MUST NOT cancel the
/// server-side AI paper generation job. Only explicit user Cancel aborts a job.
WebJobExitGuardHandle installWebJobExitGuard({
  required String cancelUrl,
  required String paperId,
  String? accessToken,
}) {
  return const _NoopWebJobExitGuardHandle();
}
