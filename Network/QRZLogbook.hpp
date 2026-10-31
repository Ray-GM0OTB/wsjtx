#ifndef QRZ_LOGBOOK_HPP__
#define QRZ_LOGBOOK_HPP__

#include <QObject>
#include <QString>
#include <QByteArray>

class QNetworkAccessManager;
class QNetworkReply;

//
// QRZLogbook - upload logged QSOs to a QRZ.com Logbook
//
// Uses the QRZ Logbook API (https://logbook.qrz.com/api) with the
// per-logbook access key from the QRZ.com logbook settings page.  Each
// call to upload() POSTs one ADIF record with ACTION=INSERT.  Results
// are reported asynchronously via the upload_finished() signal so
// that operating is never blocked by a slow or failed upload.
//
class QRZLogbook final
  : public QObject
{
  Q_OBJECT

public:
  explicit QRZLogbook (QNetworkAccessManager *, QObject * parent = nullptr);

  // adif is a single QSO record, with or without a trailing <eor>
  void upload (QString const& api_key, QString const& call, QByteArray const& adif);

  // test the key with ACTION=STATUS, result via upload_finished with an empty call
  void check_key (QString const& api_key);

  Q_SIGNAL void upload_finished (bool success, QString const& call, QString const& message) const;

private:
  void post (QString const& api_key, QByteArray const& action, QByteArray const& adif, QString const& call);
  void reply_finished (QNetworkReply *, QString const& call);

  QNetworkAccessManager * network_manager_;
};

#endif
