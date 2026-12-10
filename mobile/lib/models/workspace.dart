/// One workspace the signed-in account belongs to, as
/// `GET /api/auth/memberships` lists it (backend decisions §NEW-A-1).
///
/// The phone names a workspace by its [slug]: it is what the sign-in screen's
/// Workspace field takes and what every request carries as `X-Tenant-Slug`.
class Workspace {
  /// The organization's display name.
  final String name;

  final String slug;

  /// The workspace's sign-in page on the web, or `null` when the deployment
  /// publishes no address for it. The phone never opens it; a workspace with
  /// none cannot be signed in to, so the switcher shows it and does not offer
  /// it.
  final String? signInUrl;

  /// The workspace this session is signed in to.
  final bool current;

  /// The account owns this workspace.
  final bool isOwner;

  /// The account's role names here. The server sends them for the [current]
  /// workspace only: a session in one workspace is not told what the person
  /// may do in another.
  final List<String> roleNames;

  const Workspace({
    required this.name,
    required this.slug,
    this.signInUrl,
    this.current = false,
    this.isOwner = false,
    this.roleNames = const [],
  });

  /// Whether the switcher may offer this workspace.
  bool get canSignIn => signInUrl != null;

  /// `null` for an entry with no usable name or slug: it is left out of the
  /// list rather than shown as a row that cannot be named or entered.
  static Workspace? fromJsonOrNull(Object? raw) {
    if (raw is! Map) return null;
    final name = raw['name'];
    final slug = raw['slug'];
    if (name is! String || name.trim().isEmpty) return null;
    if (slug is! String || slug.trim().isEmpty) return null;
    final url = raw['sign_in_url'];
    final roles = raw['role_names'];
    return Workspace(
      name: name.trim(),
      slug: slug.trim(),
      signInUrl: url is String && url.trim().isNotEmpty ? url.trim() : null,
      current: raw['current'] == true,
      isOwner: raw['is_owner'] == true,
      roleNames: roles is List ? roles.whereType<String>().toList() : const [],
    );
  }
}

/// A workspace a refused sign-in names (`POST /api/auth/login` 403
/// `wrong_workspace`, backend decisions §NEW-A-2).
///
/// A listed workspace carries its [name], its web sign-in page and its
/// [slug]; the single-workspace form carries the page and a slug that is
/// null when the page is on the workspace's own domain or its address does
/// not hold the slug (backend decisions §NEW-H-1). An entry is offered as a
/// choice only when the server sent its slug. Without one it is stated with
/// its address and the person types the workspace: the phone never works a
/// slug out of an address.
class SignInWorkspaceHint {
  /// `null` for the single-workspace form, which carries a link and no name.
  final String? name;

  /// The host of the workspace's sign-in page, shown so the person can read
  /// their workspace name off it. `null` when the link is missing or is not
  /// an absolute `https` address.
  final String? address;

  final String? slug;

  const SignInWorkspaceHint({this.name, this.address, this.slug});

  static String? _text(Object? raw) =>
      raw is String && raw.trim().isNotEmpty ? raw.trim() : null;

  static String? _addressOf(Object? signInUrl) {
    final url = _text(signInUrl);
    if (url == null) return null;
    final uri = Uri.tryParse(url);
    if (uri == null || uri.scheme != 'https' || uri.host.isEmpty) return null;
    return uri.host;
  }

  /// `null` when the entry states nothing a person could act on.
  static SignInWorkspaceHint? fromJsonOrNull(Object? raw) {
    if (raw is! Map) return null;
    final hint = SignInWorkspaceHint(
      name: _text(raw['name']),
      address: _addressOf(raw['sign_in_url']),
      slug: _text(raw['slug']),
    );
    return hint.name == null && hint.address == null ? null : hint;
  }
}

/// What the sign-in screen shows for a refused sign-in that is not a wrong
/// password: the account exists and the password was right, and it does not
/// belong on the workspace typed.
class SignInRefusal {
  /// The workspaces the sign-in belongs to, as far as the server names them.
  /// Empty when it names none (an account with a second factor, or one whose
  /// other workspaces the password does not open).
  final List<SignInWorkspaceHint> workspaces;

  const SignInRefusal(this.workspaces);

  static const wrongWorkspaceCode = 'wrong_workspace';
  static const workspaceRequiredCode = 'workspace_required';

  /// The refusal in [detail], or `null` when it is any other answer.
  static SignInRefusal? fromDetail(int statusCode, Object? detail) {
    if (detail is! Map) return null;
    final code = detail['code'];
    if (statusCode == 400 && code == workspaceRequiredCode) {
      return const SignInRefusal([]);
    }
    if (statusCode != 403 || code != wrongWorkspaceCode) return null;
    final params = detail['params'];
    if (params is! Map) return const SignInRefusal([]);
    final listed = params['workspaces'];
    final hints = <SignInWorkspaceHint>[
      if (listed is List)
        for (final entry in listed) ?SignInWorkspaceHint.fromJsonOrNull(entry),
    ];
    if (hints.isEmpty) {
      // The single-workspace form: a link, no name, and a slug or null.
      final single = SignInWorkspaceHint.fromJsonOrNull({
        'sign_in_url': params['sign_in_url'],
        'slug': params['slug'],
      });
      if (single != null) hints.add(single);
    }
    return SignInRefusal(hints);
  }
}
