import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'package:feohledger_mobile/api/api_client.dart';
import 'package:feohledger_mobile/services/offline_store.dart';
import 'package:feohledger_mobile/stores/payment_store.dart';
import 'package:feohledger_mobile/utils/usd_figure_input.dart';

Map<String, dynamic> _payment(String id, {Object amount = '100.00'}) => {
      'id': id,
      'invoice_id': 'inv-$id',
      'amount': amount,
      'currency': 'USD',
      'method': 'ach',
      'status': 'completed',
      'reference': 'REF-$id',
      'created_at': '2026-01-01T12:00:00',
    };

http.Response _list(List<Map<String, dynamic>> items) => http.Response(
      jsonEncode({'items': items, 'total': items.length, 'page': 1}),
      200,
      headers: {'content-type': 'application/json'},
    );

void main() {
  final store = PaymentStore.instance;

  setUpAll(() {
    OfflineStore.instance.debugUseMemory();
  });

  setUp(() async {
    store.reset();
    await OfflineStore.instance.clear();
    ApiClient().debugConfigure();
  });

  test('fetch loads the payments with money kept as served strings', () async {
    ApiClient().debugConfigure(
      client: MockClient((req) async {
        expect(req.url.path, '/api/payments');
        return _list([_payment('1', amount: '1234.56'), _payment('2')]);
      }),
    );

    await store.fetch();

    expect(store.payments, hasLength(2));
    expect(store.payments.first.amountDisplay, '1234.56');
    expect(store.loading, isFalse);
    expect(store.loadError, isNull);
    expect(store.actionError, isNull);
    expect(store.fromCache, isFalse);
  });

  test('a failed fetch with no cache is a loadError, never an actionError',
      () async {
    ApiClient().debugConfigure(
      client: MockClient((req) async => http.Response(
            jsonEncode({'detail': 'Not permitted'}),
            403,
            headers: {'content-type': 'application/json'},
          )),
    );

    await store.fetch();

    expect(store.payments, isEmpty);
    expect(store.loadError, isA<ApiException>());
    expect(store.actionError, isNull);
    expect(store.loading, isFalse);
    expect(store.fromCache, isFalse);
  });

  test('offline, the last loaded list is served from the cache', () async {
    ApiClient().debugConfigure(
      client: MockClient((req) async => _list([_payment('1', amount: 99)])),
    );
    await store.fetch();
    expect(store.fromCache, isFalse);

    ApiClient().debugConfigure(
      client: MockClient((req) async => throw Exception('offline')),
    );
    await store.fetch();

    expect(store.payments, hasLength(1));
    expect(store.payments.single.id, '1');
    expect(store.payments.single.amountDisplay, '99');
    expect(store.fromCache, isTrue);
    // A cached copy stands in for the failure: no error state over it.
    expect(store.loadError, isNull);
  });

  test('a refresh that fails with no cache keeps the rows on screen', () async {
    ApiClient().debugConfigure(
      client: MockClient((req) async => _list([_payment('1')])),
    );
    await store.fetch();
    await OfflineStore.instance.clear();

    ApiClient().debugConfigure(
      client: MockClient((req) async => throw Exception('offline')),
    );
    await store.fetch();

    // The screen says "couldn't refresh" over these; it does not blank them.
    expect(store.payments, hasLength(1));
    expect(store.loadError, isNotNull);
    expect(store.fromCache, isFalse);
  });

  test('a slow, older fetch cannot overwrite a newer one', () async {
    final slow = Completer<http.Response>();
    var calls = 0;
    ApiClient().debugConfigure(
      client: MockClient((req) async {
        calls++;
        return calls == 1 ? slow.future : _list([_payment('new')]);
      }),
    );

    final first = store.fetch();
    final second = store.fetch();
    await second;
    expect(store.payments.single.id, 'new');

    // The first request lands last, with an older list. It is discarded.
    slow.complete(_list([_payment('old')]));
    await first;

    expect(store.payments.single.id, 'new');
    expect(store.loading, isFalse);
  });

  test('a superseded fetch that fails does not raise an error', () async {
    final slow = Completer<http.Response>();
    var calls = 0;
    ApiClient().debugConfigure(
      client: MockClient((req) async {
        calls++;
        return calls == 1 ? slow.future : _list([_payment('new')]);
      }),
    );

    final first = store.fetch();
    await store.fetch();
    slow.completeError(Exception('offline'));
    await first;

    expect(store.loadError, isNull);
    expect(store.payments.single.id, 'new');
  });

  test('reset drops the list and every flag', () async {
    ApiClient().debugConfigure(
      client: MockClient((req) async => _list([_payment('1')])),
    );
    await store.fetch();

    store.reset();

    expect(store.payments, isEmpty);
    expect(store.loading, isFalse);
    expect(store.loadError, isNull);
    expect(store.actionError, isNull);
    expect(store.fromCache, isFalse);
  });

  // ── Server paging (decisions §965) ──────────────────────────────────────
  group('paging', () {
    /// A server holding [ids], answering `page` / `page_size` with the
    /// canonical envelope. [queries] records what each read asked for.
    Future<http.Response> Function(http.Request) handler(
      List<String> Function() ids, {
      List<Map<String, String>>? queries,
    }) =>
        (req) async {
          if (req.method != 'GET') {
            return http.Response(
              jsonEncode(_payment('x')),
              200,
              headers: {'content-type': 'application/json'},
            );
          }
          queries?.add(req.url.queryParameters);
          final page = int.parse(req.url.queryParameters['page'] ?? '1');
          final size = int.parse(req.url.queryParameters['page_size'] ?? '20');
          final all = ids();
          final rows = all.skip((page - 1) * size).take(size);
          return http.Response(
            jsonEncode({
              'items': [for (final id in rows) _payment(id)],
              'total': all.length,
              'page': page,
              'page_size': size,
            }),
            200,
            headers: {'content-type': 'application/json'},
          );
        };

    MockClient server(
      List<String> Function() ids, {
      List<Map<String, String>>? queries,
    }) =>
        MockClient(handler(ids, queries: queries));

    List<String> numbered(int count) => [for (var i = 0; i < count; i++) '$i'];

    test('the count is the server\'s total, and loadMore appends the next page',
        () async {
      final queries = <Map<String, String>>[];
      ApiClient().debugConfigure(
        client: server(() => numbered(45), queries: queries),
      );

      await store.fetch();

      expect(store.payments, hasLength(20));
      expect(store.total, 45);
      expect(store.hasMore, isTrue);

      await store.loadMore();

      expect(store.payments, hasLength(40));
      expect(store.payments.map((p) => p.id), numbered(40));
      expect(store.total, 45);
      expect(store.hasMore, isTrue);
      expect(queries.map((q) => q['page']), ['1', '2']);

      await store.loadMore();

      expect(store.payments.map((p) => p.id), numbered(45));
      expect(store.hasMore, isFalse);
      // Nothing left: a further call reads nothing.
      await store.loadMore();
      expect(queries, hasLength(3));
    });

    test('every page of the filtered list carries the filter', () async {
      final queries = <Map<String, String>>[];
      ApiClient().debugConfigure(
        client: server(() => numbered(23), queries: queries),
      );

      await store.setNeedsUsdFigure(true);
      await store.loadMore();

      expect(store.payments, hasLength(23));
      expect(store.total, 23);
      expect(queries, hasLength(2));
      expect(queries[1]['page'], '2');
      expect(
        queries.every((q) => q['needs_usd_figure'] == 'true'),
        isTrue,
      );
    });

    test('recording a figure re-reads from page 1: no row skipped or repeated',
        () async {
      var ids = numbered(45);
      final queries = <Map<String, String>>[];
      ApiClient().debugConfigure(
        client: server(() => ids, queries: queries),
      );
      await store.setNeedsUsdFigure(true);
      await store.loadMore();
      expect(store.payments, hasLength(40));

      // The figure lands: payment 3 no longer needs one, so every later row
      // moves up a place on the server.
      ids = ids.where((id) => id != '3').toList();
      queries.clear();
      final outcome = await store.recordUsdFigure(
        '3',
        const UsdFigureBody(
          usdAmount: '10.00',
          rateSource: 'Bank daily rate',
          rateAsOf: '2026-07-01',
        ),
      );

      expect(outcome.ok, isTrue);
      expect(queries.single['page'], '1');
      expect(store.total, 44);
      expect(store.payments, hasLength(20));
      expect(store.payments.any((p) => p.id == '3'), isFalse);

      await store.loadMore();
      await store.loadMore();

      // Every payment still outstanding, once each.
      expect(store.payments.map((p) => p.id), ids);
      expect(store.hasMore, isFalse);
    });

    test('a row a later page repeats is kept once', () async {
      var ids = numbered(30);
      ApiClient().debugConfigure(client: server(() => ids));
      await store.fetch();

      // Someone else's payment arrives at the head between the two reads,
      // pushing row 19 onto page 2.
      ids = ['new', ...ids];
      await store.loadMore();

      final loaded = store.payments.map((p) => p.id).toList();
      expect(loaded.toSet(), hasLength(loaded.length));
      expect(loaded.where((id) => id == '19'), hasLength(1));
    });

    test('a failed next page is a loadMoreError over the rows already loaded',
        () async {
      var offline = false;
      final live = handler(() => numbered(45));
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          if (offline) throw Exception('offline');
          return live(req);
        }),
      );
      await store.fetch();

      offline = true;
      await store.loadMore();

      expect(store.payments, hasLength(20));
      expect(store.loadMoreError, isNotNull);
      expect(store.loadError, isNull);
      expect(store.loadingMore, isFalse);
      expect(store.hasMore, isTrue);

      // Trying again reads the same page.
      offline = false;
      await store.loadMore();
      expect(store.payments, hasLength(40));
      expect(store.loadMoreError, isNull);
    });

    test('a page still loading when the filter changes is discarded', () async {
      final slow = Completer<http.Response>();
      final live = handler(() => numbered(45));
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          if (req.url.queryParameters['page'] == '2') return slow.future;
          if (req.url.queryParameters['needs_usd_figure'] == 'true') {
            return _list([_payment('needs')]);
          }
          return live(req);
        }),
      );
      await store.fetch();

      final more = store.loadMore();
      await store.setNeedsUsdFigure(true);
      slow.complete(_list([_payment('late')]));
      await more;

      expect(store.payments.map((p) => p.id), ['needs']);
      expect(store.total, 1);
      expect(store.loadingMore, isFalse);
    });

    test('no next page is read while a fetch is in flight', () async {
      final slow = Completer<http.Response>();
      final refreshAsked = Completer<void>();
      var gets = 0;
      final live = handler(() => numbered(45));
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          gets++;
          if (gets == 2) {
            refreshAsked.complete();
            return slow.future;
          }
          return live(req);
        }),
      );
      await store.fetch();

      final refresh = store.fetch();
      await store.loadMore();
      await refreshAsked.future;
      await store.loadMore();
      // The refresh's own read, and no page 2 beside it.
      expect(gets, 2);
      expect(store.loadingMore, isFalse);

      slow.complete(_list([_payment('a')]));
      await refresh;
      expect(store.payments.single.id, 'a');
    });

    test('a saved copy is the first page only, and offers no next page',
        () async {
      var offline = false;
      final live = handler(() => numbered(45));
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          if (offline) throw Exception('offline');
          return live(req);
        }),
      );
      await store.fetch();
      await store.loadMore();

      offline = true;
      await store.fetch();

      expect(store.fromCache, isTrue);
      expect(store.payments, hasLength(20));
      expect(store.total, 20);
      expect(store.hasMore, isFalse);
    });

    test('reset drops the paging state', () async {
      ApiClient().debugConfigure(client: server(() => numbered(45)));
      await store.fetch();
      await store.loadMore();

      store.reset();

      expect(store.payments, isEmpty);
      expect(store.total, 0);
      expect(store.hasMore, isFalse);
    });
  });

  // ── The US-dollar figure for the 1099 (decisions §942) ──────────────────
  group('US-dollar figure', () {
    const body = UsdFigureBody(
      usdAmount: '2190.00',
      rateSource: 'Bank daily rate',
      rateAsOf: '2026-07-01',
    );

    test('the filter asks the server for the payments that need a figure, '
        'and only while it is on', () async {
      final queries = <Map<String, String>>[];
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          queries.add(req.url.queryParameters);
          return _list([_payment('1')]);
        }),
      );

      await store.fetch();
      await store.setNeedsUsdFigure(true);
      expect(store.needsUsdFigure, isTrue);
      await store.setNeedsUsdFigure(false);

      expect(queries[0].containsKey('needs_usd_figure'), isFalse);
      expect(queries[1]['needs_usd_figure'], 'true');
      expect(queries[2].containsKey('needs_usd_figure'), isFalse);
    });

    test('the filtered list never stands in for the whole history offline',
        () async {
      var offline = false;
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          if (offline) throw Exception('offline');
          return req.url.queryParameters['needs_usd_figure'] == 'true'
              ? _list([_payment('needs')])
              : _list([_payment('1'), _payment('2')]);
        }),
      );
      await store.fetch();
      await store.setNeedsUsdFigure(true);
      expect(store.payments.map((p) => p.id), ['needs']);

      offline = true;
      await store.setNeedsUsdFigure(false);

      expect(store.payments.map((p) => p.id), ['1', '2']);
      expect(store.fromCache, isTrue);
    });

    test('reset turns the filter off', () async {
      ApiClient().debugConfigure(
        client: MockClient((req) async => _list([])),
      );
      await store.setNeedsUsdFigure(true);
      store.reset();
      expect(store.needsUsdFigure, isFalse);
    });

    test('recording PUTs the figure as the text typed, then re-reads the list',
        () async {
      final calls = <String>[];
      Object? sent;
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          calls.add('${req.method} ${req.url.path}');
          if (req.method == 'PUT') {
            sent = jsonDecode(req.body);
            return http.Response(
              jsonEncode(_payment('1')),
              200,
              headers: {'content-type': 'application/json'},
            );
          }
          return _list([_payment('1')]);
        }),
      );

      final outcome = await store.recordUsdFigure('1', body);

      expect(outcome.ok, isTrue);
      expect(calls, [
        'PUT /api/payments/1/usd-reported-amount',
        'GET /api/payments',
      ]);
      // A string, never a JSON number a float could have passed through, and
      // no acknowledgement nobody gave.
      expect(sent, {
        'usd_amount': '2190.00',
        'rate_source': 'Bank daily rate',
        'rate_as_of': '2026-07-01',
      });
    });

    test('a confirmed figure carries acknowledge_implausible', () async {
      Object? sent;
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          if (req.method == 'PUT') {
            sent = jsonDecode(req.body);
            return http.Response(jsonEncode(_payment('1')), 200);
          }
          return _list([]);
        }),
      );

      await store.recordUsdFigure('1', body.acknowledged());

      expect((sent as Map)['acknowledge_implausible'], isTrue);
    });

    test('a refusal comes back coded, and is not a failed refresh', () async {
      ApiClient().debugConfigure(
        client: MockClient((req) async {
          if (req.method == 'PUT') {
            return http.Response(
              jsonEncode({
                'detail': {
                  'code': 'payment_usd_figure_implausible',
                  'message': 'server english',
                  'params': {
                    'expected_amount': '10843.00',
                    'rate': '1.0843',
                    'rate_as_of': '2026-07-01',
                  },
                },
              }),
              409,
              headers: {'content-type': 'application/json'},
            );
          }
          return _list([_payment('1')]);
        }),
      );
      await store.fetch();

      final outcome = await store.recordUsdFigure('1', body);

      expect(outcome.ok, isFalse);
      expect((outcome.detail as Map)['code'], 'payment_usd_figure_implausible');
      expect(store.loadError, isNull);
      expect(store.payments, hasLength(1));
    });
  });
}
