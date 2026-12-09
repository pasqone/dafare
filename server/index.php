<?php
// dafare sync endpoint: stores todo lists in _data/ (never touched by deploy-p).
//   GET  ?list=NAME             -> file content, header ETag (404 if new)
//   PUT  ?list=NAME + If-Match  -> save; 409 if someone else saved in between
// Access needs "Authorization: Bearer <token>"; config.php holds only its hash.

header('Cache-Control: no-store');
header('X-Content-Type-Options: nosniff');

function fail(int $code, string $msg): never {
    http_response_code($code);
    header('Content-Type: text/plain; charset=utf-8');
    echo $msg . "\n";
    exit;
}

$config = @include __DIR__ . '/config.php';
if (!is_array($config) || empty($config['token_hash'])) fail(500, 'config.php missing');

// Some hosts hide the Authorization header from PHP: try the usual places.
$auth = $_SERVER['HTTP_AUTHORIZATION'] ?? $_SERVER['REDIRECT_HTTP_AUTHORIZATION'] ?? '';
if ($auth === '' && function_exists('getallheaders')) {
    foreach (getallheaders() as $k => $v) if (strcasecmp($k, 'Authorization') === 0) $auth = $v;
}
$token = preg_match('/^Bearer\s+(\S+)$/', $auth, $m) ? $m[1] : '';
if (!hash_equals($config['token_hash'], hash('sha256', $token))) {
    usleep(300000); // slow down guessing
    fail(401, 'unauthorized');
}

$name = $_GET['list'] ?? '';
if (!preg_match('/^[A-Za-z0-9_-]{1,64}$/', $name)) fail(400, 'bad list name');

$dir = __DIR__ . '/_data';
if (!is_dir($dir)) mkdir($dir, 0700, true);
if (!file_exists("$dir/.htaccess")) file_put_contents("$dir/.htaccess", "Require all denied\nDeny from all\n");
$file = "$dir/$name.md";

$method = $_SERVER['REQUEST_METHOD'];
if ($method === 'GET') {
    if (!is_file($file)) fail(404, 'not found');
    $body = file_get_contents($file);
    header('ETag: "' . hash('sha256', $body) . '"');
    header('Content-Type: text/plain; charset=utf-8');
    echo $body;
} elseif ($method === 'PUT') {
    $new = file_get_contents('php://input');
    if (strlen($new) > 2 * 1024 * 1024) fail(413, 'too large');
    $lock = fopen("$dir/.lock", 'c');
    flock($lock, LOCK_EX); // two devices saving at once: one waits
    $current = is_file($file) ? hash('sha256', file_get_contents($file)) : '';
    $ifMatch = trim($_SERVER['HTTP_IF_MATCH'] ?? '', " \"");
    if ($current !== $ifMatch) fail(409, 'changed elsewhere'); // "" = expect a new file
    $tmp = "$file.tmp";
    file_put_contents($tmp, $new);
    rename($tmp, $file);
    header('ETag: "' . hash('sha256', $new) . '"');
    echo "ok\n";
} else {
    fail(405, 'method not allowed');
}
