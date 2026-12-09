// CloudFront Function (viewer-request) for the SPA distribution (infra/frontend.tf).
//
// The build is two kinds of document (docs/decisions.md §278, §711):
//
//   - the public website, PRERENDERED — the home page, pricing, the landing
//     pages and the legal documents, one .html file each, with their text in
//     the HTML so a crawler reads it without running JavaScript;
//   - the app, ONE client-rendered document, index.html (adapter-static's
//     `fallback`, frontend/vite.config.ts), which every app route renders from.
//
// What a request gets depends on the host as well as the path:
//
//   - On the platform APEX (APEX_HOST), a public page is its prerendered file;
//     an app route the apex really serves (signup, find-your-workspace, the
//     QuickBooks entry pages, …) is index.html; anything else is a real 404.
//     Before this, every unknown path on the apex answered 200 with the SPA
//     shell — a "soft 404" that search engines read as duplicate content.
//   - On every OTHER host — a workspace (<slug>.<apex>), the distribution's own
//     *.cloudfront.net name, a customer's vanity host — every route is
//     index.html, exactly as before. A workspace's `/` is its dashboard, and a
//     workspace has no business in a search index: its robots.txt says so.
//
// A vanity host reaches this distribution through the VM's Caddy, which
// rewrites Host to the apex (CloudFront refuses a Host it has no alias for) and
// sends the visitor's own host in X-Forwarded-Host (Caddy's reverse_proxy does
// by default). So a request is the apex's only when the forwarded host, if
// there is one, is the apex too. A visitor who sends a false X-Forwarded-Host
// to the apex gets the SPA shell, never anything another host would not see.
//
// The rewritten URI is the cache key, and every file it can name is the same
// for every host, so the host-dependent choice never mixes up cached copies.
//
// A request for a missing file under a listed prefix stays a missing file: S3
// answers 404 (the bucket policy grants CloudFront s3:ListBucket for exactly
// that), never index.html with a 200.
//
// frontend/src/lib/deploy/spaRouter.test.ts runs this exact code against the
// real build inputs and holds PAGES and APEX_APP_ROUTES equal to
// frontend/src/lib/seo/sitePages.ts, which the sitemap is generated from.
//
// cloudfront-js-2.0 runtime. No exports: CloudFront calls `handler` by name.
// APEX_HOST is substituted by Terraform (frontend.tf) with var.domain_name;
// left as the placeholder, no host is the apex and every route is the SPA.

var APEX_HOST = '__APEX_HOST__';

var FILE_PREFIXES = ['/_app/', '/marketing/'];

var ROOT_FILES = [
	'/apple-touch-icon.png',
	'/email-mark.png',
	'/favicon.ico',
	'/favicon.svg',
	'/icon-192.png',
	'/icon-512.png',
	'/icon-maskable-512.png',
	'/index.html',
	'/logo-mark.svg',
	'/manifest.webmanifest',
	'/og-image.png'
];

// Public page → its prerendered file. Apex only.
var PAGES = {
	'/': '/home.html',
	'/pricing': '/pricing.html',
	'/bookkeeping-firms': '/bookkeeping-firms.html',
	'/multi-client-accounts-payable': '/multi-client-accounts-payable.html',
	'/approve-bills-by-email': '/approve-bills-by-email.html',
	'/legal': '/legal.html',
	'/legal/privacy': '/legal/privacy.html',
	'/legal/terms': '/legal/terms.html',
	'/legal/dpa': '/legal/dpa.html',
	'/legal/sub-processors': '/legal/sub-processors.html',
	'/legal/accessibility': '/legal/accessibility.html',
	'/legal/cookies': '/legal/cookies.html'
};

// App routes the apex serves as the SPA. An entry ending in '/' is a subtree.
var APEX_APP_ROUTES = [
	'/signup',
	'/signup/',
	'/verify',
	'/find-workspace',
	'/login',
	'/login/',
	'/erp/quickbooks/',
	'/download'
];

// Generated at build time from the page list; the apex's own.
var APEX_FILES = ['/robots.txt', '/sitemap.xml'];

var NOT_FOUND_HTML =
	'<!doctype html><html lang="en"><head><meta charset="utf-8">' +
	'<meta name="viewport" content="width=device-width, initial-scale=1">' +
	'<meta name="robots" content="noindex"><title>Page not found · FeohLedger</title>' +
	'<style>:root{color-scheme:dark light}body{margin:0;min-height:100vh;display:grid;place-items:center;' +
	'font-family:system-ui,sans-serif;background:#0f1117;color:#e2e4ea}' +
	'@media (prefers-color-scheme:light){body{background:#f4f5f8;color:#171a24}}' +
	'main{max-width:32rem;padding:2rem;text-align:center}a{color:inherit;font-weight:600}</style>' +
	'</head><body><main><h1>Page not found</h1>' +
	'<p>There is no page at this address.</p>' +
	'<p><a href="/">Go to the FeohLedger home page</a> or <a href="/find-workspace">find your workspace</a>.</p>' +
	'</main></body></html>';

var WORKSPACE_ROBOTS = 'User-agent: *\nDisallow: /\n';

function headerValue(headers, name) {
	var h = headers[name];
	return h && h.value ? String(h.value) : '';
}

function bareHost(value) {
	// The first entry of a list, lower-cased, without a port or trailing dot.
	var host = value.split(',')[0].trim().toLowerCase();
	var colon = host.lastIndexOf(':');
	if (colon !== -1 && host.indexOf(']') === -1) host = host.slice(0, colon);
	while (host.length && host.charAt(host.length - 1) === '.') host = host.slice(0, -1);
	return host;
}

function isApex(request) {
	var headers = request.headers || {};
	if (bareHost(headerValue(headers, 'host')) !== APEX_HOST) return false;
	var forwarded = headerValue(headers, 'x-forwarded-host');
	return forwarded === '' || bareHost(forwarded) === APEX_HOST;
}

function withoutTrailingSlash(uri) {
	var trimmed = uri.replace(/\/+$/, '');
	return trimmed === '' ? '/' : trimmed;
}

function isApexAppRoute(uri) {
	for (var i = 0; i < APEX_APP_ROUTES.length; i++) {
		var route = APEX_APP_ROUTES[i];
		if (route.charAt(route.length - 1) === '/') {
			if (uri.indexOf(route) === 0) return true;
		} else if (withoutTrailingSlash(uri) === route) {
			return true;
		}
	}
	return false;
}

function respond(status, description, contentType, body) {
	return {
		statusCode: status,
		statusDescription: description,
		headers: {
			'content-type': { value: contentType },
			'cache-control': { value: 'no-cache' },
			'strict-transport-security': { value: 'max-age=31536000; includeSubDomains' },
			'x-content-type-options': { value: 'nosniff' }
		},
		body: { encoding: 'text', data: body }
	};
}

function handler(event) {
	var request = event.request;
	var uri = request.uri;

	for (var i = 0; i < FILE_PREFIXES.length; i++) {
		if (uri.indexOf(FILE_PREFIXES[i]) === 0) {
			return request;
		}
	}
	if (ROOT_FILES.indexOf(uri) !== -1) {
		return request;
	}

	var apex = isApex(request);

	if (APEX_FILES.indexOf(uri) !== -1) {
		if (apex) return request;
		if (uri === '/robots.txt') {
			return respond(200, 'OK', 'text/plain; charset=utf-8', WORKSPACE_ROBOTS);
		}
		return respond(404, 'Not Found', 'text/html; charset=utf-8', NOT_FOUND_HTML);
	}

	if (apex) {
		var page = PAGES[withoutTrailingSlash(uri)];
		if (page) {
			request.uri = page;
			return request;
		}
		if (!isApexAppRoute(uri)) {
			return respond(404, 'Not Found', 'text/html; charset=utf-8', NOT_FOUND_HTML);
		}
	}

	// The query string travels separately (request.querystring), so a route's
	// ?filter=… state survives the rewrite untouched.
	request.uri = '/index.html';
	return request;
}
