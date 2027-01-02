// The signed-in person's own address change (`/api/auth/account/email`,
// backend decisions §952; decisions §974): the status read, asking with the
// account step-up, and cancelling.
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/models/account_step_up.dart';
import 'package:feohledger_mobile/stores/account_email_store.dart';

http.Response _json(Object body, [int status = 200]) => http.Response(
  jsonEncode(body),
  status,
  headers: {'content-type': 'application/json'},
);

http.Response _refused(int status, String code, [Map<String, dynamic>? extra]) =>
    _json({
      'detail': {'code': code, 'message': 'server english', 'params': {}, ...?extra},
    }, status);

const _pending = {
  'new_email': 'new@acme.com',
  'expires_at': '2026-12-25T17:00:00Z',
};

void main() {
  final store = AccountEmailStore.instance;

  setUp(() {
    store.reset();
    ApiClient().debugConfigure();
  });

  void serve(Future<http.Response> Function(http.Request req) handler) =>
      ApiClient().debugConfigure(client: MockClient(handler));

  group('fetch', () {
    test('reads whether the session may ask and the waiting request', () async {
      serve((req) async {
        expect(req.method, 'GET');
        expect(req.url.path, '/api/auth/account/email');
        return _json({'can_change': true, 'reason': null, 'pending': _pending});
      });

      await store.fetch();

      expect(store.loadError, isNull);
      expect(store.status!.canChange, isTrue);
      expect(store.status!.pending!.newEmail, 'new@acme.com');
      expect(
        store.status!.pending!.expiresAt.toUtc(),
        DateTime.utc(2026, 12, 25, 17),
      );
    });

    test('keeps the reason a session or account may not', () async {
      serve(
        (req) async => _json({
          'can_change': false,
          'reason': 'email_change_managed',
          'pending': null,
        }),
      );

      await store.fetch();

      expect(store.status!.canChange, isFalse);
      expect(store.status!.reason, 'email_change_managed');
      expect(store.status!.pending, isNull);
    });

    test('a reply that does not say yes offers nothing', () async {
      serve((req) async => _json({'pending': {'new_email': ''}}));

      await store.fetch();

      expect(store.status!.canChange, isFalse);
      expect(store.status!.pending, isNull);
    });

    test('a failed read is a load error and no status', () async {
      serve((req) async => http.Response('boom', 500));

      await store.fetch();

      expect(store.status, isNull);
      expect(store.loadError, isNotNull);
      expect(store.loading, isFalse);
    });
  });

  group('ask', () {
    test('sends only the proofs given and shows the request as waiting',
        () async {
      late Map<String, dynamic> body;
      serve((req) async {
        expect(req.method, 'POST');
        expect(req.url.path, '/api/auth/account/email');
        body = jsonDecode(req.body) as Map<String, dynamic>;
        return _json(_pending, 202);
      });

      final refusal = await store.ask('new@acme.com', password: 'pw');

      expect(refusal, isNull);
      expect(body, {
        'new_email': 'new@acme.com',
        'step_up': {'password': 'pw'},
      });
      expect(store.status!.canChange, isTrue);
      expect(store.status!.pending!.newEmail, 'new@acme.com');
    });

    test('sends the authenticator code beside the password', () async {
      late Map<String, dynamic> body;
      serve((req) async {
        body = jsonDecode(req.body) as Map<String, dynamic>;
        return _json(_pending, 202);
      });

      await store.ask('new@acme.com', password: 'pw', code: '123456');

      expect(body['step_up'], {'password': 'pw', 'code': '123456'});
    });

    test('returns the step-up the server asks for and changes nothing',
        () async {
      serve(
        (req) async => _refused(403, kAccountStepUpRequired, {
          'needs': ['password', 'second_factor'],
        }),
      );

      final refusal = await store.ask('new@acme.com', password: 'pw');

      expect(refusal!.code, kAccountStepUpRequired);
      expect(accountProofsFromRefusal(refusal.detail), [
        AccountProof.password,
        AccountProof.secondFactor,
      ]);
      expect(store.status, isNull);
      expect(store.loadError, isNull);
    });

    for (final code in kEmailChangeLockCodes) {
      test('a $code refusal becomes the status', () async {
        serve((req) async {
          if (req.method == 'GET') {
            return _json({'can_change': true, 'pending': _pending});
          }
          return _refused(code == 'account_proof_required' ? 403 : 409, code);
        });
        await store.fetch();

        final refusal = await store.ask('new@acme.com', password: 'pw');

        expect(refusal!.code, code);
        expect(store.status!.canChange, isFalse);
        expect(store.status!.reason, code);
        // The waiting request is still there to cancel.
        expect(store.status!.pending!.newEmail, 'new@acme.com');
      });
    }

    test('a refusal with no code carries a sentence, not an exception dump',
        () async {
      serve((req) async => http.Response('boom', 500));

      final refusal = await store.ask('new@acme.com', password: 'pw');

      expect(refusal!.code, isNull);
      expect(refusal.message, isNot(contains('ApiException')));
    });
  });

  group('cancel', () {
    test('drops the waiting request and keeps the rest', () async {
      final calls = <String>[];
      serve((req) async {
        calls.add(req.method);
        if (req.method == 'GET') {
          return _json({'can_change': true, 'pending': _pending});
        }
        return http.Response('', 204);
      });
      await store.fetch();

      final refusal = await store.cancel();

      expect(refusal, isNull);
      expect(calls, ['GET', 'DELETE']);
      expect(store.status!.pending, isNull);
      expect(store.status!.canChange, isTrue);
      expect(store.cancelling, isFalse);
    });

    test('a refused cancel leaves the request waiting', () async {
      serve((req) async {
        if (req.method == 'GET') {
          return _json({'can_change': true, 'pending': _pending});
        }
        return _refused(403, 'account_proof_required');
      });
      await store.fetch();

      final refusal = await store.cancel();

      expect(refusal!.code, 'account_proof_required');
      expect(store.status!.pending, isNotNull);
      expect(store.cancelling, isFalse);
      // The lock is the section's status, as it is when met on asking.
      expect(store.status!.canChange, isFalse);
      expect(store.status!.reason, 'account_proof_required');
    });
  });

  test('reset drops the status and an answer still in flight', () async {
    serve((req) async => _json({'can_change': true, 'pending': _pending}));
    final read = store.fetch();
    store.reset();
    await read;

    expect(store.status, isNull);
    expect(store.loading, isFalse);
  });
}
