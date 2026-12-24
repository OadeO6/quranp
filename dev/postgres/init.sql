-- Runs once, when the local database is first created. One server with one
-- database per system, as in production: each system signs in as its own role
-- and cannot connect to the other's database.
-- These passwords protect nothing: the server only listens on this machine.

CREATE ROLE quranp LOGIN PASSWORD 'quranp-dev';
CREATE DATABASE quranp OWNER quranp;
REVOKE CONNECT ON DATABASE quranp FROM PUBLIC;

CREATE ROLE jobline LOGIN PASSWORD 'jobline-dev';
CREATE DATABASE jobline OWNER jobline;
REVOKE CONNECT ON DATABASE jobline FROM PUBLIC;
