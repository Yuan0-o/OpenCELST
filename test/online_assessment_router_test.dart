import 'package:flutter_test/flutter_test.dart';
import 'package:opencelst/core/navigation/online_assessment_router.dart';

void main() {
  group('isOnlineAssessmentUrl', () {
    test('accepts legacy hosts and app.opencelst.cv routes', () {
      expect(isOnlineAssessmentUrl('https://login.opencelst.cv/'), isTrue);
      expect(isOnlineAssessmentUrl('https://signup.opencelst.cv/'), isTrue);
      expect(isOnlineAssessmentUrl('https://issue.opencelst.cv/?ticket=OC-1'), isTrue);
      expect(isOnlineAssessmentUrl('http://app.opencelst.cv/'), isTrue);
      expect(isOnlineAssessmentUrl('https://app.opencelst.cv/issue?ticket=OC-9'), isTrue);
      expect(isOnlineAssessmentUrl('https://app.opencelst.cv/login?next=https://app.opencelst.cv/'), isTrue);
    });

    test('rejects non-http schemes, external hosts and static assets', () {
      expect(isOnlineAssessmentUrl(''), isFalse);
      expect(isOnlineAssessmentUrl('ftp://app.opencelst.cv/'), isFalse);
      expect(isOnlineAssessmentUrl('javascript:alert(1)'), isFalse);
      expect(isOnlineAssessmentUrl('https://example.com/issue'), isFalse);
      expect(isOnlineAssessmentUrl('https://opencelst.cv/download'), isFalse);

      for (final prefix in ['/media/', '/papers/', '/assets/', '/fonts/', '/canvaskit/', '/icons/']) {
        expect(isOnlineAssessmentUrl('https://app.opencelst.cv${prefix}item'), isFalse, reason: prefix);
      }
      for (final ext in ['.json', '.mp4', '.mp3', '.zip', '.wasm', '.otf', '.bin', '.js', '.css']) {
        expect(isOnlineAssessmentUrl('https://app.opencelst.cv/file$ext'), isFalse, reason: ext);
      }
    });
  });

  group('resolveOnlineAssessmentDestination', () {
    test('maps issue routes, tickets and login/signup next redirects', () {
      expect(
        resolveOnlineAssessmentDestination('https://app.opencelst.cv/issue?ticket=OC-42'),
        (target: OnlineAssessmentTarget.issue, ticket: 'OC-42'),
      );
      expect(
        resolveOnlineAssessmentDestination('https://app.opencelst.cv/issue/index.html?ticket=%20%20'),
        (target: OnlineAssessmentTarget.issue, ticket: null),
      );
      expect(
        resolveOnlineAssessmentDestination('https://app.opencelst.cv/?tab=issue&ticket=T-7'),
        (target: OnlineAssessmentTarget.issue, ticket: 'T-7'),
      );
      expect(
        resolveOnlineAssessmentDestination('https://issue.opencelst.cv/?ticket=OC-9'),
        (target: OnlineAssessmentTarget.issue, ticket: 'OC-9'),
      );
      expect(
        resolveOnlineAssessmentDestination(
          'https://app.opencelst.cv/login?next=https%3A%2F%2Fapp.opencelst.cv%2Fissue%3Fticket%3DOC-88',
        ),
        (target: OnlineAssessmentTarget.issue, ticket: 'OC-88'),
      );
      expect(
        resolveOnlineAssessmentDestination(
          'https://app.opencelst.cv/signup/index.html?next=https%3A%2F%2Fevil.example%2Fissue',
        ),
        (target: OnlineAssessmentTarget.home, ticket: null),
      );
      expect(
        resolveOnlineAssessmentDestination('://bad-url'),
        (target: OnlineAssessmentTarget.home, ticket: null),
      );
    });
  });

  group('OnlineAssessmentRouter', () {
    test('increments seq, records lastEvent and notifies listeners', () {
      final router = OnlineAssessmentRouter.instance;
      router.reset();
      final baseSeq = router.seq;
      var notified = 0;
      void listener() => notified++;
      router.addListener(listener);
      addTearDown(() {
        router.removeListener(listener);
        router.reset();
      });

      final evt = router.requestReturn('  https://app.opencelst.cv/issue?ticket=OC-55  ');
      expect(evt.seq, baseSeq + 1);
      expect(evt.url, 'https://app.opencelst.cv/issue?ticket=OC-55');
      expect(evt.target, OnlineAssessmentTarget.issue);
      expect(evt.ticket, 'OC-55');
      expect(router.lastEvent, evt);
      expect(notified, 1);

      router.reset();
      expect(router.lastEvent, isNull);
    });
  });
}
