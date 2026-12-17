import React from 'react';
import {beforeEach, describe, expect, it, vi} from 'vitest';
import {render, screen, fireEvent} from '@testing-library/react';
import {Environments} from './Environments';

beforeEach(() => vi.restoreAllMocks());
describe('Gespeicherte Environments', () => {
  it('shows names, active state and a plain text credential warning when confirmed', () => {
    render(<Environments names={['Team', 'Test']} activeName="Team" credentialStorage="plaintext"/>);
    expect(screen.getByText('Team', {selector: 'strong'})).toBeInTheDocument();
    expect(screen.getByRole('option', {name:'Team (aktiv)'})).toBeInTheDocument();
    expect(screen.getByText(/lokal dauerhaft unverschlüsselt gespeichert/)).toBeInTheDocument();
  });
  it('does not claim encryption when the backend policy is unknown', () => {
    render(<Environments/>);
    expect(screen.getByText(/noch nicht bestätigt/)).toBeInTheDocument();
    expect(screen.getByText(/Noch keine Environments/)).toBeInTheDocument();
  });
  it('saves a trimmed name only for a clean setup and confirms overwrites', () => {
    const save=vi.fn(), confirm=vi.spyOn(window,'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
    const {rerender}=render(<Environments names={['Team']} onSave={save} dirty/>);
    fireEvent.change(screen.getByLabelText('Neuer Environment-Name'),{target:{value:' Team '}});
    expect(screen.getByRole('button',{name:'Environment speichern'})).toBeDisabled();
    rerender(<Environments names={['Team']} onSave={save}/>);
    fireEvent.click(screen.getByRole('button',{name:'Environment speichern'}));
    expect(save).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button',{name:'Environment speichern'}));
    expect(confirm).toHaveBeenCalledTimes(2); expect(save).toHaveBeenCalledWith('Team', {github_token:'', aihub_api_key:''});
    expect(screen.getByLabelText('Neuer Environment-Name')).toHaveValue('');
  });
  it('confirms delete and protects unsaved edits on activation', () => {
    const activate=vi.fn(), remove=vi.fn(), confirm=vi.spyOn(window,'confirm').mockReturnValueOnce(false).mockReturnValue(true);
    render(<Environments names={['Team','Test']} activeName="Team" dirty onActivate={activate} onDelete={remove}/>);
    fireEvent.change(screen.getByLabelText('Environment auswählen'),{target:{value:'Test'}});
    fireEvent.click(screen.getByRole('button',{name:'Environment aktivieren'})); expect(activate).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button',{name:'Environment aktivieren'})); expect(activate).toHaveBeenCalledWith('Test');
    fireEvent.click(screen.getByRole('button',{name:'Environment löschen'})); expect(remove).toHaveBeenCalledWith('Test'); expect(confirm).toHaveBeenCalledTimes(3);
  });
  it('disables every operation while busy', () => {
    render(<Environments names={['Team']} busy onSave={vi.fn()} onActivate={vi.fn()} onDelete={vi.fn()}/>);
    expect(screen.getByLabelText('Environment auswählen')).toBeDisabled();
    expect(screen.getByLabelText('Neuer Environment-Name')).toBeDisabled();
    expect(screen.getByRole('button',{name:'Environment aktivieren'})).toBeDisabled();
    expect(screen.getByRole('button',{name:'Environment löschen'})).toBeDisabled();
    expect(screen.getByRole('button',{name:'Environment speichern'})).toBeDisabled();
  });
});

it('explains target-only key retention and clears supplied credentials on submit', () => {
  const save=vi.fn();
  render(<Environments names={['Team']} onSave={save}/>);
  expect(screen.getByText(/Leere Schlüsselfelder übernehmen keine Schlüssel/)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Neuer Environment-Name'), {target:{value:'Other'}});
  fireEvent.change(screen.getByLabelText('GitHub Token für dieses Environment'), {target:{value:'secret-token'}});
  fireEvent.change(screen.getByLabelText('AI-Hub API Key für dieses Environment'), {target:{value:'secret-key'}});
  fireEvent.click(screen.getByRole('button',{name:'Environment speichern'}));
  expect(save).toHaveBeenCalledWith('Other', {github_token:'secret-token', aihub_api_key:'secret-key'});
  expect(screen.getByLabelText('GitHub Token für dieses Environment')).toHaveValue('');
  expect(screen.getByLabelText('AI-Hub API Key für dieses Environment')).toHaveValue('');
  fireEvent.change(screen.getByLabelText('Neuer Environment-Name'), {target:{value:'Team'}});
  expect(screen.getByText(/ausschließlich die Schlüssel dieses Ziel-Environments/)).toBeInTheDocument();
});
