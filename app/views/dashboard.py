from django.contrib.auth.decorators import login_required
from django.shortcuts import render

from ..models import AIRecommendation, YearlyCostSnapshot
from ..services import compute_dashboard_metrics, format_money, record_yearly_cost_snapshot
from .common import base_context


@login_required
def dashboard_view(request):
    ctx = base_context(request, active_nav='dashboard')
    metrics = compute_dashboard_metrics(request.user)
    ctx.update(metrics)
    ctx['recommendations'] = AIRecommendation.objects.filter(user=request.user)[:4]
    return render(request, 'dashboard.html', ctx)


@login_required
def stats_view(request):
    ctx = base_context(request, active_nav='stats')
    metrics = compute_dashboard_metrics(request.user)
    ctx.update(metrics)
    snapshots = list(YearlyCostSnapshot.objects.filter(user=request.user)[:12])
    if not snapshots and metrics['active_count'] > 0:
        snap = record_yearly_cost_snapshot(request.user)
        snapshots = [snap]
    for s in snapshots:
        s.formatted_monthly = format_money(s.total_monthly, metrics['main_currency'])
        s.formatted_yearly = format_money(s.total_yearly, metrics['main_currency'])
    ctx['cost_snapshots'] = snapshots
    return render(request, 'stats.html', ctx)
