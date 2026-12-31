from django.urls import path
from django.conf import settings
from django.conf.urls.static import static

from . import views
from .render_api import QueueView
from .exports import MixExport, StemArchive

urlpatterns = [
    path('api/render-queue/', QueueView.as_view()),
    path('api/render-queue/<str:action>/', QueueView.as_view()),
    path('api/render-jobs/<uuid:id>/<str:action>/', QueueView.as_view()),
    path('api/models/', views.ModelCapabilitiesView.as_view()),
    path('api/mix/dynamic/<uuid:id>/export/', MixExport.as_view()),
    path('api/mix/dynamic/<uuid:id>/stems.zip', StemArchive.as_view()),
    path('api/search/', views.YouTubeSearchView.as_view()),
    path('api/source-file/all/', views.SourceFileListView.as_view()),
    path(
        'api/source-file/file/',
        views.SourceFileView.as_view({
            'post': 'create',
            'delete': 'perform_destroy'
        })),
    path('api/source-file/youtube/', views.YTLinkInfoView.as_view()),
    path('api/source-track/', views.SourceTrackListView.as_view()),
    path('api/source-track/<uuid:id>/',
         views.SourceTrackRetrieveUpdateDestroyView.as_view()),
    path('api/source-track/file/', views.FileSourceTrackView.as_view()),
    path('api/source-track/youtube/', views.YTSourceTrackView.as_view()),
    path('api/batch/items/', views.BatchSubmissionView.as_view()),
    path('api/mix/static/', views.StaticMixCreateView.as_view()),
    path('api/mix/static/<uuid:id>/',
         views.StaticMixRetrieveDestroyView.as_view()),
    path('api/mix/dynamic/', views.DynamicMixCreateView.as_view()),
    path('api/mix/dynamic/<uuid:id>/',
         views.DynamicMixRetrieveDestroyView.as_view()),
    path('api/task/', views.YTAudioDownloadTaskListView.as_view()),
    path('api/task/<uuid:id>/',
         views.YTAudioDownloadTaskRetrieveView.as_view()),
    path('api/local-folder/', views.LocalFolderConfigView.as_view()),
    path('api/local-folder/<str:kind>/<uuid:id>/', views.LocalFolderView.as_view()),
    path('api/recovery/scan/', views.RecoveryScanView.as_view()),
    path('api/recovery/import/', views.RecoveryImportView.as_view())
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
