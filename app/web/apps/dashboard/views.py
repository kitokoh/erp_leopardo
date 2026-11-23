from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.urls import reverse

@login_required
def dashboard_view(request):
    # Pour l'instant, une simple réponse pour que l'URL fonctionne
    # Plus tard, on rendra un vrai template avec des données.
    active_company_name = request.session.get('active_company_name', 'N/A')
    # NOTE: this used to be an f-string containing the literal template tag
    # `{% url 'users:logout' %}`. Two bugs in one line:
    #   1. `{` opened an f-string expression -> SyntaxError, the module could
    #      not even be imported (the whole dashboard app was dead).
    #   2. Even escaped, a `{% %}` tag is NOT interpreted inside a raw
    #      HttpResponse, so the link would have rendered as literal text.
    # `reverse()` resolves the real URL at runtime, which is what a raw
    # HttpResponse needs.
    logout_url = reverse('users:logout')
    return HttpResponse(
        f"<h1>Dashboard Principal</h1>"
        f"<p>Société active: {active_company_name}</p>"
        f"<p><a href=\"{logout_url}\">Déconnexion</a></p>"
    )
    # context = {
    #     'page_title': 'Tableau de Bord',
    #     'active_company_name': active_company_name,
    # }
    # return render(request, 'dashboard/main_dashboard.html', context)

