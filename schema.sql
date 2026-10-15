CREATE DATABASE IF NOT EXISTS hostel_course CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE hostel_course;

CREATE TABLE IF NOT EXISTS employees (
 id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 full_name VARCHAR(150) NOT NULL,
 login VARCHAR(60) NOT NULL UNIQUE,
 password_hash VARCHAR(255) NOT NULL,
 role ENUM('admin','reception') NOT NULL,
 active BOOLEAN NOT NULL DEFAULT TRUE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS guests (
 id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 full_name VARCHAR(150) NOT NULL,
 birth_date DATE NOT NULL,
 passport VARCHAR(32) NOT NULL UNIQUE,
 phone VARCHAR(32),
 email VARCHAR(120),
 INDEX guest_name (full_name),
 INDEX guest_phone (phone)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS room_types (
 id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 name VARCHAR(80) NOT NULL UNIQUE,
 nightly_rate DECIMAL(12,2) NOT NULL CHECK(nightly_rate >= 0)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS rooms (
 id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 number VARCHAR(20) NOT NULL UNIQUE,
 floor SMALLINT NOT NULL,
 room_type_id INT UNSIGNED NOT NULL,
 maintenance BOOLEAN NOT NULL DEFAULT FALSE,
 FOREIGN KEY(room_type_id) REFERENCES room_types(id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS beds (
 id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 room_id INT UNSIGNED NOT NULL,
 label VARCHAR(25) NOT NULL,
 maintenance BOOLEAN NOT NULL DEFAULT FALSE,
 UNIQUE(room_id,label),
 FOREIGN KEY(room_id) REFERENCES rooms(id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS bookings (
 id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 created_by INT UNSIGNED NOT NULL,
 arrival DATE NOT NULL,
 departure DATE NOT NULL,
 checked_in DATE,
 checked_out DATE,
 status ENUM('confirmed','staying','completed','cancelled','new') NOT NULL DEFAULT 'new',
 created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
 CHECK(departure > arrival),
 CHECK(checked_out IS NULL OR (checked_in IS NOT NULL AND checked_out >= checked_in)),
 INDEX booking_dates (arrival, departure),
 INDEX booking_departures (departure),
 INDEX booking_actual_in (checked_in),
 INDEX booking_actual_out (checked_out),
 FOREIGN KEY(created_by) REFERENCES employees(id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS booking_beds (
 booking_id INT UNSIGNED NOT NULL,
 bed_id INT UNSIGNED NOT NULL,
 guest_id INT UNSIGNED NOT NULL,
 nightly_rate DECIMAL(12,2) NOT NULL CHECK(nightly_rate >= 0),
 PRIMARY KEY(booking_id,bed_id),
 UNIQUE(booking_id,guest_id),
 FOREIGN KEY(booking_id) REFERENCES bookings(id),
 FOREIGN KEY(bed_id) REFERENCES beds(id),
 FOREIGN KEY(guest_id) REFERENCES guests(id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS payments (
 id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 booking_id INT UNSIGNED NOT NULL,
 employee_id INT UNSIGNED NOT NULL,
 operation ENUM('payment','refund') NOT NULL,
 method ENUM('cash','card','transfer') NOT NULL,
 amount DECIMAL(12,2) NOT NULL CONSTRAINT payments_amount_nonnegative CHECK(amount >= 0),
 paid_at DATE NOT NULL,
 INDEX payment_date (paid_at),
 FOREIGN KEY(booking_id) REFERENCES bookings(id),
 FOREIGN KEY(employee_id) REFERENCES employees(id)
) ENGINE=InnoDB;

CREATE OR REPLACE SQL SECURITY INVOKER VIEW booking_balances AS
SELECT b.id, COALESCE(c.total,0) AS total, COALESCE(p.paid,0) AS paid
FROM bookings b
LEFT JOIN (
 SELECT bb.booking_id, SUM(bb.nightly_rate)*DATEDIFF(b.departure,b.arrival) AS total
 FROM booking_beds bb JOIN bookings b ON b.id=bb.booking_id GROUP BY bb.booking_id,b.arrival,b.departure
) c ON c.booking_id=b.id
LEFT JOIN (
 SELECT booking_id, SUM(CASE operation WHEN 'payment' THEN amount ELSE -amount END) AS paid
 FROM payments GROUP BY booking_id
) p ON p.booking_id=b.id;
