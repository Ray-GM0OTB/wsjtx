#include "QRZLogbook.hpp"

#include <QNetworkAccessManager>
#include <QNetworkRequest>
#include <QNetworkReply>
#include <QUrl>
#include <QUrlQuery>

#include "revision_utils.hpp"

#include "moc_QRZLogbook.cpp"

namespace
{
  char const * const qrz_logbook_api_url = "https://logbook.qrz.com/api";

  QByteArray form_field (QByteArray const& name, QByteArray const& value)
  {
    // percent encode everything that is not unreserved so that '&',
    // '=', '+' etc. in ADIF free text fields survive intact
    return name + '=' + QUrl::toPercentEncoding (QString::fromUtf8 (value));
  }
}

QRZLogbook::QRZLogbook (QNetworkAccessManager * network_manager, QObject * parent)
  : QObject {parent}
  , network_manager_ {network_manager}
{
}

void QRZLogbook::upload (QString const& api_key, QString const& call, QByteArray const& adif)
{
  auto record = adif.trimmed ();
  if (!record.toLower ().endsWith ("<eor>"))
    {
      record += " <eor>";
    }
  post (api_key, "INSERT", record, call);
}

void QRZLogbook::check_key (QString const& api_key)
{
  post (api_key, "STATUS", QByteArray {}, QString {});
}

void QRZLogbook::post (QString const& api_key, QByteArray const& action, QByteArray const& adif, QString const& call)
{
  auto key = api_key.trimmed ();
  if (key.isEmpty ())
    {
      Q_EMIT upload_finished (false, call, tr ("no QRZ Logbook API key configured"));
      return;
    }

#if QT_VERSION < QT_VERSION_CHECK (5, 15, 0)
  if (QNetworkAccessManager::Accessible != network_manager_->networkAccessible ())
    {
      // try and recover network access for QNAM
      network_manager_->setNetworkAccessible (QNetworkAccessManager::Accessible);
    }
#endif

  QNetworkRequest request {QUrl {qrz_logbook_api_url}};
  request.setHeader (QNetworkRequest::ContentTypeHeader, "application/x-www-form-urlencoded");
  // QRZ requires an identifiable User-Agent of the form Application/version
  request.setHeader (QNetworkRequest::UserAgentHeader, QString {"WSJT-X/%1"}.arg (version ()).left (128));

  QByteArray body = form_field ("KEY", key.toUtf8 ()) + '&' + form_field ("ACTION", action);
  if (adif.size ())
    {
      body += '&' + form_field ("ADIF", adif);
    }

  auto * reply = network_manager_->post (request, body);
  connect (reply, &QNetworkReply::finished, this, [this, reply, call] {
      reply_finished (reply, call);
    });
}

void QRZLogbook::reply_finished (QNetworkReply * reply, QString const& call)
{
  reply->deleteLater ();
  if (reply->error () != QNetworkReply::NoError)
    {
      Q_EMIT upload_finished (false, call, reply->errorString ());
      return;
    }

  // Response is a URL-encoded name=value list, e.g.
  //   RESULT=OK&LOGID=130877825&COUNT=1
  //   RESULT=FAIL&REASON=...
  // ACTION=STATUS nests its fields inside DATA using &amp; separators,
  // flatten them so CALLSIGN, COUNT etc. are visible at the top level
  auto body = QString::fromUtf8 (reply->readAll ()).trimmed ();
  body.replace ("&amp;", "&");
  QUrlQuery response {body};
  auto result = response.queryItemValue ("RESULT", QUrl::FullyDecoded).toUpper ();
  auto reason = response.queryItemValue ("REASON", QUrl::FullyDecoded);

  if ("OK" == result || "REPLACE" == result)
    {
      if (call.isEmpty ())    // key check via ACTION=STATUS
        {
          auto book = response.queryItemValue ("CALLSIGN", QUrl::FullyDecoded);
          auto count = response.queryItemValue ("COUNT", QUrl::FullyDecoded);
          Q_EMIT upload_finished (true, call, tr ("key OK%1%2")
                                  .arg (book.size () ? tr (", logbook %1").arg (book) : QString {})
                                  .arg (count.size () ? tr (", %1 QSOs").arg (count) : QString {}));
        }
      else
        {
          Q_EMIT upload_finished (true, call, tr ("uploaded"));
        }
    }
  else if ("AUTH" == result)
    {
      Q_EMIT upload_finished (false, call, reason.size () ? reason : tr ("invalid API key or insufficient privileges"));
    }
  else
    {
      Q_EMIT upload_finished (false, call, reason.size () ? reason
                              : tr ("unexpected response: %1").arg (response.toString (QUrl::FullyDecoded).left (100)));
    }
}
