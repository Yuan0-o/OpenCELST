typedef BackRequestedCallback = void Function();

abstract class WebBackGuardHandle {
  void dispose();
}

class _NoopWebBackGuardHandle implements WebBackGuardHandle {
  const _NoopWebBackGuardHandle();

  @override
  void dispose() {}
}

WebBackGuardHandle installWebBackGuard({
  required BackRequestedCallback onBackRequested,
  bool confirmBeforeUnload = false,
}) {
  return const _NoopWebBackGuardHandle();
}
