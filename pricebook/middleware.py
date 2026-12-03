class BrowserPolicy:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.setdefault('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'; object-src 'none'")
        response.setdefault('Permissions-Policy','camera=(), microphone=(), geolocation=()')
        if not request.path.startswith('/assets/'):
            response['Cache-Control'] = 'no-store, private'
        return response
