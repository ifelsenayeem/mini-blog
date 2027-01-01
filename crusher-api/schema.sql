-- Created automatically the first time the database starts.
-- Weights are in kg, times are Indian time, amounts are in rupees.

CREATE TABLE weighments (                      -- one row per ticket, as it stands now
  id            VARCHAR(20)   NOT NULL PRIMARY KEY,   -- SR NO + date of first weighment: 1001-20261130
  sr_no         INT UNSIGNED  NOT NULL,
  record_type   ENUM('PENDING', 'REGULAR', 'MISC', 'CANCELED') NOT NULL,
  vehicle_no    VARCHAR(20)   NOT NULL,
  gross_kg      INT UNSIGNED  NULL,
  tare_kg       INT UNSIGNED  NULL,
  net_kg        INT UNSIGNED  NULL,
  in_time       DATETIME      NOT NULL,
  out_time      DATETIME      NULL,
  product       VARCHAR(200)  NULL,
  customer      VARCHAR(200)  NULL,
  payment       ENUM('CASH', 'CREDIT') NULL,
  amount        DECIMAL(12,2) NULL,
  transporter   VARCHAR(200)  NULL,
  destination   VARCHAR(200)  NULL,
  dc_no         VARCHAR(200)  NULL,
  permit_no     VARCHAR(200)  NULL,
  extra         JSON          NOT NULL,               -- any other EVB fields
  warnings      JSON          NOT NULL,               -- odd things worth checking
  change_no     BIGINT UNSIGNED NOT NULL UNIQUE,      -- the latest row in weighment_history
  created_at    DATETIME      NOT NULL,
  updated_at    DATETIME      NOT NULL,
  INDEX (sr_no),
  INDEX (vehicle_no),
  INDEX (customer),
  INDEX (in_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE weighment_history (               -- every message that changed a ticket, exactly as it was sent
  change_no     BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  weighment_id  VARCHAR(20)   NOT NULL,
  sender        VARCHAR(100)  NOT NULL,
  received_at   DATETIME      NOT NULL,
  message       JSON          NOT NULL,
  INDEX (weighment_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
